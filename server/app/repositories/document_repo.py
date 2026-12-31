from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentVersion, IngestionJob


def find_duplicate_by_sha256(db: Session, workspace_id: uuid.UUID, sha256: str) -> Document | None:
    return db.execute(
        select(Document).where(Document.workspace_id == workspace_id, Document.sha256 == sha256)
    ).scalar_one_or_none()


def create_document_record(
    db: Session,
    *,
    doc_id: uuid.UUID,
    workspace_id: uuid.UUID,
    owner_id: uuid.UUID,
    filename: str,
    storage_key: str,
    mime_type: str,
    file_size: int,
    sha256: str,
    visibility: str = "workspace",
) -> Document:
    doc = Document(
        id=doc_id,
        workspace_id=workspace_id,
        owner_id=owner_id,
        filename=filename,
        storage_key=storage_key,
        mime_type=mime_type,
        file_size=file_size,
        sha256=sha256,
        visibility=visibility,
        status="UPLOADED",
        progress_pct=0,
        active_version=1,
    )
    ver = DocumentVersion(
        document_id=doc_id,
        version_number=1,
        storage_key=storage_key,
        sha256=sha256,
    )
    job = IngestionJob(
        document_id=doc_id,
        state="UPLOADED",
        attempt_count=0,
    )
    db.add_all([doc, ver, job])
    db.flush()
    return doc


def list_documents_for_user(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    search: str | None = None,
    status: str | None = None,
    visibility: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> tuple[list[Document], int]:
    stmt = select(Document).where(Document.workspace_id == workspace_id)
    if role != "admin":
        stmt = stmt.where(
            or_(Document.visibility == "workspace", Document.owner_id == user_id)
        )
    if search:
        stmt = stmt.where(Document.filename.ilike(f"%{search.strip()}%"))
    if status:
        stmt = stmt.where(Document.status == status.upper())
    if visibility:
        stmt = stmt.where(Document.visibility == visibility.lower())

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    items = (
        db.execute(
            stmt.order_by(Document.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return list(items), total


def get_document_in_workspace(db: Session, workspace_id: uuid.UUID, doc_id: uuid.UUID) -> Document | None:
    return db.execute(
        select(Document).where(Document.id == doc_id, Document.workspace_id == workspace_id)
    ).scalar_one_or_none()
