from __future__ import annotations

import logging
import uuid

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis_client import publish_workspace_index_generation
from app.core.security import sanitize_filename, validate_file_content
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.models.document import Document, IngestionJob
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.audit_repo import record_audit_event
from app.repositories.document_repo import create_document_record, find_duplicate_by_sha256
from app.repositories.index_state_repo import bump_workspace_index_generation
from app.schemas.document import DocumentResponse, DocumentUploadItemResult, DocumentUploadResponse

logger = logging.getLogger(__name__)


def enqueue_ingestion_job(db: Session, doc: Document, *, reason: str = "upload") -> IngestionJob:
    """Create an IngestionJob and dispatch Celery task against Memurai/Redis."""
    from app.workers.tasks import ingest_document_task

    job = IngestionJob(document_id=doc.id, state="QUEUED", attempt_count=0)
    db.add(job)
    doc.status = "QUEUED"
    doc.progress_pct = 5
    doc.error_message = None
    db.commit()
    db.refresh(job)

    try:
        async_res = ingest_document_task.delay(str(doc.id), str(job.id))
        job.celery_task_id = async_res.id
        db.commit()
        db.refresh(doc)
        db.refresh(job)
        logger.info("Enqueued ingestion task_id=%s doc_id=%s reason=%s", async_res.id, doc.id, reason)
    except Exception as exc:
        logger.warning("Failed to enqueue ingestion task for doc_id=%s: %s", doc.id, exc)
        doc.status = "UPLOADED"
        doc.progress_pct = 0
        doc.error_message = f"Queue unavailable: {exc}"
        job.state = "FAILED"
        job.error_detail = str(exc)
        db.commit()
        db.refresh(doc)
    return job


async def handle_document_uploads(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    files: list[UploadFile],
    visibility: str = "workspace",
) -> DocumentUploadResponse:
    cfg = get_settings()
    storage = get_storage_backend(cfg)
    max_bytes = cfg.max_upload_size_mb * 1024 * 1024
    allowed_exts = cfg.allowed_extension_set

    results: list[DocumentUploadItemResult] = []
    uploaded_count = 0
    duplicate_count = 0
    rejected_count = 0

    for up in files:
        safe_name = sanitize_filename(up.filename or "document")
        data = await up.read(max_bytes + 1)
        try:
            ext, mime_type = validate_file_content(safe_name, data, allowed_exts, max_bytes)
        except ValueError as exc:
            rejected_count += 1
            results.append(
                DocumentUploadItemResult(filename=safe_name, status="rejected", detail=str(exc))
            )
            continue

        sha = compute_sha256(data)
        existing = find_duplicate_by_sha256(db, workspace_id, sha)
        if existing is not None:
            duplicate_count += 1
            results.append(
                DocumentUploadItemResult(
                    filename=safe_name,
                    status="duplicate",
                    detail=f"Duplicate of '{existing.filename}' (identical SHA-256).",
                    document=DocumentResponse.model_validate(existing),
                )
            )
            continue

        doc_id = uuid.uuid4()
        storage_key = build_storage_key(str(workspace_id), str(doc_id), 1, ext)
        file_size = storage.save_bytes(storage_key, data, content_type=mime_type)
        try:
            doc = create_document_record(
                db,
                doc_id=doc_id,
                workspace_id=workspace_id,
                owner_id=user_id,
                filename=safe_name,
                storage_key=storage_key,
                mime_type=mime_type,
                file_size=file_size,
                sha256=sha,
                visibility=visibility,
            )
            record_audit_event(
                db,
                event_type="document.uploaded",
                user_id=user_id,
                workspace_id=workspace_id,
                resource_type="document",
                resource_id=str(doc_id),
                metadata={"filename": safe_name, "file_size": file_size, "mime_type": mime_type, "visibility": visibility},
            )
            db.commit()
            db.refresh(doc)
        except Exception:
            db.rollback()
            storage.delete(storage_key)
            raise

        uploaded_count += 1
        enqueue_ingestion_job(db, doc, reason="upload")
        results.append(
            DocumentUploadItemResult(
                filename=safe_name,
                status="uploaded",
                document=DocumentResponse.model_validate(doc),
            )
        )

    return DocumentUploadResponse(
        results=results,
        uploaded_count=uploaded_count,
        duplicate_count=duplicate_count,
        rejected_count=rejected_count,
    )


def delete_document_and_files(
    db: Session,
    *,
    doc: Document,
    user_id: uuid.UUID,
) -> None:
    storage = get_storage_backend()
    keys_to_delete = {doc.storage_key} | {v.storage_key for v in doc.versions}
    doc_uuid = doc.id
    doc_id = str(doc.id)
    ws_id = doc.workspace_id
    filename = doc.filename

    # 1. Remove canonical DB doc (cascades versions, chunks, jobs) + bump index_generation in ONE txn
    db.delete(doc)
    db.flush()
    new_gen = bump_workspace_index_generation(db, ws_id)
    record_audit_event(
        db,
        event_type="document.deleted",
        user_id=user_id,
        workspace_id=ws_id,
        resource_type="document",
        resource_id=doc_id,
        metadata={"filename": filename, "index_generation": new_gen},
    )
    db.commit()

    # 2. Coordinated cleanup: remove Qdrant points (wait=True) — record durable audit event if cleanup fails
    qdrant_cleanup_error: str | None = None
    try:
        QdrantStore().delete_document_points(ws_id, doc_uuid)
    except Exception as exc:
        qdrant_cleanup_error = str(exc)
        logger.warning("Qdrant cleanup pending for doc_id=%s: %s", doc_id, exc)
        record_audit_event(
            db,
            event_type="document.cleanup_pending",
            user_id=user_id,
            workspace_id=ws_id,
            resource_type="document",
            resource_id=doc_id,
            metadata={"target": "qdrant", "error": qdrant_cleanup_error[:500]},
        )
        db.commit()

    # 3. Post-commit best-effort Redis/Memurai fast invalidation
    publish_workspace_index_generation(str(ws_id), new_gen)

    # 4. Coordinated cleanup: remove original files from D:\rag\storage\documents
    for key in keys_to_delete:
        try:
            storage.delete(key)
        except Exception as exc:
            logger.warning("Filesystem cleanup pending for key=%s: %s", key, exc)
            record_audit_event(
                db,
                event_type="document.cleanup_pending",
                user_id=user_id,
                workspace_id=ws_id,
                resource_type="document",
                resource_id=doc_id,
                metadata={"target": "filesystem", "storage_key": key, "error": str(exc)[:500]},
            )
            db.commit()
