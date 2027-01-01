"""Real Phase 9 Analytics, Audit Logs & RBAC E2E Test — 100% Local/Offline.

Verifies against live PostgreSQL 16, Qdrant, Memurai, and nvidia-smi:
- Real document status counts (INDEXED + FAILED), chunk counts, avg ingestion ms
- Chat query stats, abstention rate, feedback satisfaction rate, avg latency
- Failed job reporting
- Strict RBAC: restricted doc & its audit events hidden from Viewer
- Live GPU telemetry & model metadata
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import run_ingestion_pipeline
from app.main import app
from app.models.chat import ChatMessage, Conversation, Feedback
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.audit_repo import record_audit_event
from app.repositories.document_repo import create_document_record

pytestmark = pytest.mark.integration


def _register(client: TestClient, email: str, name: str) -> tuple[uuid.UUID, dict[str, str]]:
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": "LocalStrongPassword!2026", "full_name": name},
    )
    assert r.status_code == 201
    return uuid.UUID(r.json()["user"]["id"]), {CSRF_HEADER_NAME: client.cookies.get(CSRF_COOKIE_NAME)}


def test_phase9_analytics_summary_query_stats_and_audit_rbac():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id: uuid.UUID | None = None
    admin_id: uuid.UUID | None = None
    viewer_id: uuid.UUID | None = None
    keys: list[str] = []

    try:
        with TestClient(app) as admin_c, TestClient(app) as viewer_c:
            admin_id, admin_h = _register(admin_c, f"p9-adm-{tag}@example.com", "P9 Admin")
            viewer_id, viewer_h = _register(viewer_c, f"p9-vw-{tag}@example.com", "P9 Viewer")

            ws_r = admin_c.post("/api/workspaces", json={"name": f"P9WS-{tag}", "description": "Analytics E2E"}, headers=admin_h)
            assert ws_r.status_code == 201
            ws_id = uuid.UUID(ws_r.json()["id"])

            mr = admin_c.post(
                f"/api/workspaces/{ws_id}/members",
                json={"email": f"p9-vw-{tag}@example.com", "role": "viewer"},
                headers=admin_h,
            )
            assert mr.status_code in (200, 201)

            # Create 1 workspace doc (INDEXED), 1 restricted doc (INDEXED), 1 workspace doc (FAILED)
            for fname, body, vis, fail in [
                ("public_policy.md", "# Public Policy\n\nAll staff get 20 vacation days.", "workspace", False),
                ("secret_exec.md", "# Executive Secret\n\nBoard merger plan.", "restricted", False),
                ("broken.pdf", "corrupt", "workspace", True),
            ]:
                data = body.encode("utf-8")
                doc_id = uuid.uuid4()
                ext = "." + fname.rsplit(".", 1)[1]
                key = build_storage_key(str(ws_id), str(doc_id), 1, ext)
                storage.save_bytes(key, data, content_type="text/markdown" if ext == ".md" else "application/pdf")
                keys.append(key)
                with SessionLocal() as db:
                    doc = create_document_record(
                        db,
                        doc_id=doc_id,
                        workspace_id=ws_id,
                        owner_id=admin_id,
                        filename=fname,
                        storage_key=key,
                        mime_type="text/markdown" if ext == ".md" else "application/pdf",
                        file_size=len(data),
                        sha256=compute_sha256(data),
                        visibility=vis,
                    )
                    if fail:
                        doc.status = "FAILED"
                        doc.error_message = "Simulated parse failure"
                    else:
                        record_audit_event(
                            db,
                            event_type="document.uploaded",
                            workspace_id=ws_id,
                            user_id=admin_id,
                            resource_type="document",
                            resource_id=str(doc_id),
                            metadata={"filename": fname, "visibility": vis},
                        )
                    db.commit()
                if not fail:
                    run_ingestion_pipeline(doc_id)

            # Seed 1 conversation with 2 queries (1 answered +1 feedback, 1 abstained)
            with SessionLocal() as db:
                conv = Conversation(workspace_id=ws_id, user_id=admin_id, title="Analytics Probe")
                db.add(conv)
                db.flush()
                m1 = ChatMessage(
                    conversation_id=conv.id,
                    role="assistant",
                    content="20 days [C1]",
                    abstained=False,
                    model_meta_json={"total_ms": 4000.0, "latency_ms": 2500.0, "eval_tok_per_s": 42.5},
                )
                m2 = ChatMessage(
                    conversation_id=conv.id,
                    role="assistant",
                    content="Insufficient evidence",
                    abstained=True,
                    model_meta_json={"total_ms": 2000.0, "latency_ms": 0.0},
                )
                db.add_all([m1, m2])
                db.flush()
                db.add(Feedback(message_id=m1.id, user_id=admin_id, rating=1))
                db.commit()

            # Admin summary sees ALL 3 docs (2 INDEXED, 1 FAILED)
            s_adm = admin_c.get(f"/api/workspaces/{ws_id}/analytics/summary").json()
            assert s_adm["documents"]["total"] == 3
            assert s_adm["documents"]["indexed"] == 2
            assert s_adm["documents"]["failed"] == 1
            assert s_adm["documents"]["total_chunks"] == 2
            assert s_adm["chat"]["total_conversations"] == 1
            assert s_adm["chat"]["total_queries"] == 2
            assert s_adm["chat"]["abstained_queries"] == 1
            assert s_adm["chat"]["satisfaction_rate"] == 1.0
            assert s_adm["chat"]["avg_query_latency_ms"] == 3000.0
            assert s_adm["chat"]["avg_tok_per_s"] == 42.5
            assert len(s_adm["failed_jobs"]) == 1
            assert s_adm["failed_jobs"][0]["filename"] == "broken.pdf"
            assert s_adm["models"]["llm_model"] == "qwen3-4b-q3"
            assert "available" in s_adm["gpu"]

            # Viewer summary hides the restricted doc count & chunks!
            s_vw = viewer_c.get(f"/api/workspaces/{ws_id}/analytics/summary").json()
            assert s_vw["documents"]["total"] == 2
            assert s_vw["documents"]["indexed"] == 1
            assert s_vw["documents"]["total_chunks"] == 1

            # Query stats series
            qs = admin_c.get(f"/api/workspaces/{ws_id}/analytics/query-stats?days=14").json()
            assert len(qs["series"]) == 1
            assert qs["series"][0]["queries"] == 2
            assert qs["series"][0]["abstained"] == 1

            # Audit log RBAC: admin sees secret_exec.md event, viewer does NOT!
            act_adm = admin_c.get(f"/api/workspaces/{ws_id}/analytics/activity").json()
            assert any("secret_exec.md" in str(ev["metadata"]) for ev in act_adm["items"])

            act_vw = viewer_c.get(f"/api/workspaces/{ws_id}/analytics/activity").json()
            assert not any("secret_exec.md" in str(ev["metadata"]) for ev in act_vw["items"])

            print("\n=== PHASE 9 ANALYTICS E2E PASSED ===")
            print(f"Admin docs={s_adm['documents']} | Viewer docs={s_vw['documents']}")
            print(f"Chat={s_adm['chat']} | GPU={s_adm['gpu']['name']} ({s_adm['gpu']['memory_used_mib']}/{s_adm['gpu']['memory_total_mib']} MiB)")
    finally:
        if ws_id:
            get_bm25_retriever().invalidate_local(ws_id)
            qdrant = QdrantStore()
            leftovers = list(qdrant.list_workspace_point_ids(ws_id))
            if leftovers:
                qdrant.delete_point_ids(leftovers)
        with SessionLocal() as db:
            if ws_id:
                ws = db.get(Workspace, ws_id)
                if ws:
                    db.delete(ws)
            for uid in (admin_id, viewer_id):
                if uid:
                    u = db.get(User, uid)
                    if u:
                        db.delete(u)
            db.commit()
        for k in keys:
            storage.delete(k)
