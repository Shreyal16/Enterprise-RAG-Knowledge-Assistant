"""Real Phase 5 Hybrid Retrieval E2E Tests — 100% Offline, ZERO MOCKS.

Verifies against live PostgreSQL 16, Qdrant v1.21.0, Memurai 4.1.2,
Ollama nomic-embed-text, and CUDA CrossEncoder:
- Semantic match via Dense (Qdrant)
- Exact technical ID match (`XKCD-9042-BETA`) via BM25 (PG-backed)
- RRF consensus fusion & CrossEncoder CUDA reranking
- Memurai key loss triggers durable PostgreSQL reconciliation
- Restricted documents NEVER leak to unauthorized users via dense, BM25, RRF, rerank, or selected context
- Deleted document disappears from BM25 immediately via durable generation bump
"""
from __future__ import annotations

import uuid

import pytest

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import run_ingestion_pipeline
from app.models.document import Document
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMembership
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.auth_repo import create_user
from app.repositories.document_repo import create_document_record
from app.repositories.workspace_repo import create_workspace_with_owner
from app.services.document_service import delete_document_and_files

pytestmark = pytest.mark.integration


def _add_and_ingest(ws_id, owner_id, filename, text, visibility="workspace") -> tuple[uuid.UUID, str]:
    storage = get_storage_backend()
    data = text.encode("utf-8")
    doc_id = uuid.uuid4()
    ext = "." + filename.rsplit(".", 1)[1]
    key = build_storage_key(str(ws_id), str(doc_id), 1, ext)
    storage.save_bytes(key, data, content_type="text/markdown" if ext == ".md" else "text/plain")
    with SessionLocal() as db:
        create_document_record(
            db,
            doc_id=doc_id,
            workspace_id=ws_id,
            owner_id=owner_id,
            filename=filename,
            storage_key=key,
            mime_type="text/markdown" if ext == ".md" else "text/plain",
            file_size=len(data),
            sha256=compute_sha256(data),
            visibility=visibility,
        )
        db.commit()
    res = run_ingestion_pipeline(doc_id)
    assert res["status"] == "INDEXED"
    return doc_id, key


def test_phase5_hybrid_retrieval_bm25_reconcile_and_security():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id = owner_id = viewer_id = None
    keys: list[str] = []
    doc_ids: dict[str, uuid.UUID] = {}

    try:
        with SessionLocal() as db:
            owner = create_user(db, f"p5-admin-{tag}@example.com", "unused", "P5 Admin")
            viewer = create_user(db, f"p5-view-{tag}@example.com", "unused", "P5 Viewer")
            ws, _m, _idx = create_workspace_with_owner(db, f"P5WS-{tag}", None, owner.id)
            db.add(WorkspaceMembership(workspace_id=ws.id, user_id=viewer.id, role="viewer"))
            db.commit()
            owner_id, viewer_id, ws_id = owner.id, viewer.id, ws.id

        for label, fname, body, vis in [
            ("leave", "leave-policy.md", "# Annual Leave\n\nFull-time employees accrue 20 days of paid annual vacation leave in 2026, increasing to 24 days after 5 years.", "workspace"),
            ("tech", "release-spec.txt", "Mandatory rollback protocol identifier XKCD-9042-BETA applies to production database migrations during maintenance windows.", "workspace"),
            ("meals", "travel-meals.txt", "Domestic business travel meal reimbursement is capped at 75 USD per day with itemized receipts.", "workspace"),
            ("secret", "board-secret.md", "# Board Secret\n\nProject Hyperion merger budget is 95 million USD. Code XKCD-9042-BETA is referenced privately.", "restricted"),
        ]:
            did, key = _add_and_ingest(ws_id, owner_id, fname, body, vis)
            doc_ids[label] = did
            keys.append(key)

        with SessionLocal() as db:
            # 1. Semantic + rerank query as viewer
            r1 = run_hybrid_retrieval(
                db,
                query="How many paid vacation days do employees get?",
                workspace_id=ws_id,
                user_id=viewer_id,
                role="viewer",
                config=RetrievalConfig(rerank_enabled=True, final_context_count=3),
            )
            assert r1.reranker_device == "cuda"
            assert len(r1.selected_context) >= 1
            assert r1.selected_context[0].document_name == "leave-policy.md"
            assert r1.selected_context[0].citation_id == "C1"

            # 2. Exact identifier query via BM25 + RRF — viewer MUST NOT see board-secret.md!
            r2 = run_hybrid_retrieval(
                db,
                query="XKCD-9042-BETA",
                workspace_id=ws_id,
                user_id=viewer_id,
                role="viewer",
                config=RetrievalConfig(rerank_enabled=True, final_context_count=5),
            )
            assert any(c.document_name == "release-spec.txt" for c in r2.bm25_results)
            for stage in (r2.dense_results, r2.bm25_results, r2.rrf_results, r2.reranked_results, r2.selected_context):
                assert not any(c.document_name == "board-secret.md" for c in stage), "Restricted doc leaked!"

            # 3. Admin CAN retrieve restricted board-secret.md
            r3 = run_hybrid_retrieval(
                db,
                query="Project Hyperion merger budget",
                workspace_id=ws_id,
                user_id=owner_id,
                role="admin",
                config=RetrievalConfig(rerank_enabled=True, final_context_count=3),
            )
            assert any(c.document_name == "board-secret.md" for c in r3.selected_context)

            # 4. Memurai key eviction triggers durable PG reconciliation automatically
            get_redis_client().delete(f"bm25:gen:{ws_id}")
            r4 = run_hybrid_retrieval(
                db,
                query="XKCD-9042-BETA",
                workspace_id=ws_id,
                user_id=viewer_id,
                role="viewer",
                config=RetrievalConfig(rerank_enabled=False),
            )
            assert r4.bm25_meta["reconciled_from_pg"] is True
            assert r4.bm25_meta["index_generation"] == 4

            # 5. Delete release-spec.txt -> BM25 rebuilds on gen #5 and no longer returns it!
            rel_doc = db.get(Document, doc_ids["tech"])
            delete_document_and_files(db, doc=rel_doc, user_id=owner_id)
            r5 = run_hybrid_retrieval(
                db,
                query="XKCD-9042-BETA",
                workspace_id=ws_id,
                user_id=viewer_id,
                role="viewer",
                config=RetrievalConfig(rerank_enabled=False),
            )
            assert r5.bm25_meta["index_generation"] == 5
            assert r5.bm25_meta["rebuilt"] is True
            assert not any(c.document_name == "release-spec.txt" for c in r5.bm25_results)
    finally:
        get_bm25_retriever().invalidate_local(ws_id) if ws_id else None
        qdrant = QdrantStore()
        if ws_id:
            leftovers = list(qdrant.list_workspace_point_ids(ws_id))
            if leftovers:
                qdrant.delete_point_ids(leftovers)
        with SessionLocal() as db:
            if ws_id:
                ws = db.get(Workspace, ws_id)
                if ws:
                    db.delete(ws)
            for uid in (owner_id, viewer_id):
                if uid:
                    u = db.get(User, uid)
                    if u:
                        db.delete(u)
            db.commit()
        for k in keys:
            storage.delete(k)
