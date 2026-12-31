from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.redis_client import publish_workspace_index_generation
from app.core.storage import get_storage_backend
from app.ingestion.chunker import build_structure_aware_chunks
from app.ingestion.parser import parse_document
from app.models.document import Document, DocumentChunk, DocumentVersion, IngestionJob
from app.rag.embeddings.provider import get_embedding_provider
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.audit_repo import record_audit_event
from app.repositories.index_state_repo import bump_workspace_index_generation

logger = logging.getLogger(__name__)


def _update_state(db: Session, doc: Document, job: IngestionJob | None, state: str, pct: int, error: str | None = None) -> None:
    doc.status = state
    doc.progress_pct = pct
    doc.error_message = error
    if job is not None:
        job.state = state
        if error is not None:
            job.error_detail = error
        if state == "PARSING" and job.started_at is None:
            job.started_at = datetime.now(timezone.utc)
        if state in {"INDEXED", "FAILED"}:
            job.finished_at = datetime.now(timezone.utc)
    db.commit()


def run_ingestion_pipeline(document_id: uuid.UUID, job_id: uuid.UUID | None = None) -> dict:
    """Execute full idempotent local ingestion pipeline:
    PARSING -> CHUNKING -> EMBEDDING -> INDEXING -> INDEXED | FAILED

    Guarantees:
    - Never marks document INDEXED until Qdrant upsert AND PostgreSQL chunk+generation commit succeed.
    - Updates workspace_index_state.index_generation inside the exact same PostgreSQL txn.
    - Broadcasts Redis/Memurai invalidation strictly post-commit (best-effort accelerator).
    """
    cfg = get_settings()
    storage = get_storage_backend(cfg)
    t0 = time.perf_counter()

    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            logger.warning("Ingestion skipped: document_id=%s no longer exists", document_id)
            return {"status": "skipped", "reason": "document_deleted"}

        job = db.get(IngestionJob, job_id) if job_id else None
        if job is not None:
            job.attempt_count += 1
            db.commit()

        doc_id = doc.id
        ws_id = doc.workspace_id
        owner_id = doc.owner_id
        doc_name = doc.filename
        doc_version = doc.active_version
        visibility = doc.visibility
        mime_type = doc.mime_type
        storage_key = doc.storage_key

        local_path = storage.resolve_local_path(storage_key)
        temp_file: Path | None = None
        if local_path is None:
            # MinIO backend: download transiently onto D:\rag\storage\tmp
            tmp_dir = Path(cfg.temp_work_dir)
            tmp_dir.mkdir(parents=True, exist_ok=True)
            temp_file = tmp_dir / f"{doc_id}_{doc_name}"
            temp_file.write_bytes(storage.read_bytes(storage_key))
            local_path = temp_file

        try:
            # 1. PARSING
            _update_state(db, doc, job, "PARSING", 15)
            parsed = parse_document(local_path, mime_type, settings=cfg)
            doc.page_count = parsed.page_count
            db.commit()

            # 2. CHUNKING
            _update_state(db, doc, job, "CHUNKING", 35)
            chunks = build_structure_aware_chunks(
                parsed.blocks,
                document_id=doc_id,
                workspace_id=ws_id,
                document_name=doc_name,
                document_version=doc_version,
                chunk_size_tokens=cfg.chunk_size_tokens,
                chunk_overlap_tokens=cfg.chunk_overlap_tokens,
            )
            if not chunks:
                raise RuntimeError(f"Chunking produced 0 chunks for '{doc_name}'.")

            # 3. EMBEDDING (local Ollama nomic-embed-text via SharedGpuResourceManager)
            _update_state(db, doc, job, "EMBEDDING", 60)
            embedder = get_embedding_provider(cfg)
            vectors = embedder.embed_documents([c.extracted_text for c in chunks])
            if len(vectors) != len(chunks):
                raise RuntimeError("Embedding count did not match chunk count.")

            # 4. INDEXING (Qdrant upsert + atomic PostgreSQL chunk replacement & generation bump)
            _update_state(db, doc, job, "INDEXING", 85)
            qdrant = QdrantStore(cfg)
            # Idempotent clean-replace of previous points for this document
            qdrant.delete_document_points(ws_id, doc_id)
            qdrant_points = [
                {
                    "chunk_id": c.chunk_id,
                    "vector": vec,
                    "workspace_id": ws_id,
                    "document_id": doc_id,
                    "document_name": c.document_name,
                    "page_number": c.page_number,
                    "section_heading": c.section_heading,
                    "document_version": c.document_version,
                    "visibility": visibility,
                    "owner_id": owner_id,
                    "chunk_type": c.chunk_type,
                    "has_ocr_regions": bool(c.ocr_meta and c.ocr_meta.get("regions")),
                    "ocr_region_count": len(c.ocr_meta.get("regions") or []) if c.ocr_meta else 0,
                }
                for c, vec in zip(chunks, vectors)
            ]
            qdrant.upsert_chunks(qdrant_points, vector_dim=embedder.dimensions)

            try:
                # Replace canonical chunks + tokens AND bump index_generation in ONE DB txn
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc_id))
                for c in chunks:
                    db.add(
                        DocumentChunk(
                            chunk_id=c.chunk_id,
                            document_id=doc_id,
                            workspace_id=ws_id,
                            document_version=c.document_version,
                            document_name=c.document_name,
                            page_number=c.page_number,
                            page_end=c.page_end,
                            section_heading=c.section_heading,
                            chunk_type=c.chunk_type,
                            extracted_text=c.extracted_text,
                            token_count=c.token_count,
                            content_hash=c.content_hash,
                            bm25_tokens=c.bm25_tokens,
                            ocr_meta_json=c.ocr_meta,
                            embedding_model=embedder.model_name,
                            embedding_dim=embedder.dimensions,
                        )
                    )
                db.flush()
                new_gen = bump_workspace_index_generation(db, ws_id)

                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                ver = db.execute(
                    select(DocumentVersion).where(
                        DocumentVersion.document_id == doc_id,
                        DocumentVersion.version_number == doc_version,
                    )
                ).scalar_one_or_none()
                if ver is not None:
                    ver.embedding_model = embedder.model_name
                    ver.embedding_dim = embedder.dimensions
                    ver.ocr_used = parsed.ocr_used
                    ver.ingestion_ms = elapsed_ms

                if job is not None:
                    job.duration_ms = elapsed_ms
                doc.status = "INDEXED"
                doc.progress_pct = 100
                doc.error_message = None
                if job is not None:
                    job.state = "INDEXED"
                    job.error_detail = None
                    job.finished_at = datetime.now(timezone.utc)

                record_audit_event(
                    db,
                    event_type="document.indexed",
                    workspace_id=ws_id,
                    user_id=owner_id,
                    resource_type="document",
                    resource_id=str(doc_id),
                    metadata={
                        "chunk_count": len(chunks),
                        "page_count": parsed.page_count,
                        "ocr_used": parsed.ocr_used,
                        "parser": parsed.parser_name,
                        "embedding_model": embedder.model_name,
                        "index_generation": new_gen,
                        "duration_ms": elapsed_ms,
                    },
                )
                db.commit()
            except Exception:
                db.rollback()
                # Roll back Qdrant points to keep PG and Qdrant consistent
                try:
                    qdrant.delete_document_points(ws_id, doc_id)
                except Exception:
                    pass
                raise

            # Post-commit best-effort Redis/Memurai fast invalidation notification
            publish_workspace_index_generation(str(ws_id), new_gen)

            return {
                "status": "INDEXED",
                "document_id": str(doc_id),
                "chunk_count": len(chunks),
                "page_count": parsed.page_count,
                "ocr_used": parsed.ocr_used,
                "parser": parsed.parser_name,
                "index_generation": new_gen,
                "duration_ms": elapsed_ms,
            }
        except Exception as exc:
            logger.exception("Ingestion failed for document_id=%s: %s", doc_id, exc)
            db.rollback()
            doc = db.get(Document, doc_id)
            job = db.get(IngestionJob, job_id) if job_id else None
            if doc is not None:
                _update_state(db, doc, job, "FAILED", doc.progress_pct, error=str(exc)[:2000])
            raise
        finally:
            if temp_file and temp_file.exists():
                temp_file.unlink(missing_ok=True)


def check_workspace_index_consistency(db: Session, workspace_id: uuid.UUID) -> dict:
    """Compare canonical PostgreSQL chunk IDs against live Qdrant point IDs."""
    pg_ids = {
        str(cid)
        for cid in db.execute(
            select(DocumentChunk.chunk_id).where(DocumentChunk.workspace_id == workspace_id)
        ).scalars().all()
    }
    qdrant = QdrantStore()
    qd_ids = qdrant.list_workspace_point_ids(workspace_id)
    missing_in_qdrant = sorted(pg_ids - qd_ids)
    orphan_in_qdrant = sorted(qd_ids - pg_ids)
    return {
        "workspace_id": str(workspace_id),
        "consistent": len(missing_in_qdrant) == 0 and len(orphan_in_qdrant) == 0,
        "postgres_chunk_count": len(pg_ids),
        "qdrant_point_count": len(qd_ids),
        "missing_in_qdrant_count": len(missing_in_qdrant),
        "orphan_in_qdrant_count": len(orphan_in_qdrant),
        "missing_in_qdrant_sample": missing_in_qdrant[:10],
        "orphan_in_qdrant_sample": orphan_in_qdrant[:10],
    }


def reconcile_workspace_orphans(db: Session, workspace_id: uuid.UUID, actor_user_id: uuid.UUID | None = None) -> dict:
    """Idempotently remove orphan Qdrant points that no longer exist in PostgreSQL.

    Part of coordinated cross-service cleanup (PG, Qdrant, and local filesystem do NOT
    share a single distributed ACID transaction).
    """
    pg_ids = {
        str(cid)
        for cid in db.execute(
            select(DocumentChunk.chunk_id).where(DocumentChunk.workspace_id == workspace_id)
        ).scalars().all()
    }
    qdrant = QdrantStore()
    qd_ids = qdrant.list_workspace_point_ids(workspace_id)
    orphan_ids = sorted(qd_ids - pg_ids)
    removed = qdrant.delete_point_ids(orphan_ids) if orphan_ids else 0
    if removed > 0:
        record_audit_event(
            db,
            event_type="index.orphans_reconciled",
            workspace_id=workspace_id,
            user_id=actor_user_id,
            resource_type="workspace",
            resource_id=str(workspace_id),
            metadata={"removed_qdrant_orphans": removed},
        )
        db.commit()
    after = check_workspace_index_consistency(db, workspace_id)
    return {"removed_qdrant_orphans": removed, "consistency_after": after}
