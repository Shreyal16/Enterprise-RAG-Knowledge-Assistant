from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import (
    ensure_document_read_access,
    ensure_document_write_access,
    get_current_user,
    get_workspace_membership,
    require_workspace_role,
)
from app.core.database import get_db
from app.core.storage import get_storage_backend
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.ingestion.pipeline import check_workspace_index_consistency, reconcile_workspace_orphans
from app.repositories.document_repo import get_document_in_workspace, list_documents_for_user
from app.schemas.document import (
    DocumentListResponse,
    DocumentResponse,
    DocumentUpdateRequest,
    DocumentUploadResponse,
    DocumentVisibility,
)
from app.services.document_service import (
    delete_document_and_files,
    enqueue_ingestion_job,
    handle_document_uploads,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["Documents"])


@router.post("/upload", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_documents(
    workspace_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    visibility: DocumentVisibility = Form("workspace"),
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> DocumentUploadResponse:
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files provided.")
    return await handle_document_uploads(
        db,
        workspace_id=workspace_id,
        user_id=user.id,
        files=files,
        visibility=visibility,
    )


@router.get("", response_model=DocumentListResponse)
def list_documents(
    workspace_id: uuid.UUID,
    search: str | None = Query(default=None),
    doc_status: str | None = Query(default=None, alias="status"),
    visibility: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> DocumentListResponse:
    items, total = list_documents_for_user(
        db,
        workspace_id=workspace_id,
        user_id=user.id,
        role=membership.role,
        search=search,
        status=doc_status,
        visibility=visibility,
        page=page,
        page_size=page_size,
    )
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(d) for d in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/index-consistency")
def get_index_consistency(
    workspace_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(require_workspace_role("viewer")),
    db: Session = Depends(get_db),
) -> dict:
    return check_workspace_index_consistency(db, workspace_id)


@router.post("/reconcile-orphans")
def post_reconcile_orphans(
    workspace_id: uuid.UUID,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return reconcile_workspace_orphans(db, workspace_id, actor_user_id=user.id)


@router.get("/{document_id}/status")
def get_document_status(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_read_access(doc, user, membership)
    return {
        "id": str(doc.id),
        "status": doc.status,
        "progress_pct": doc.progress_pct,
        "page_count": doc.page_count,
        "error_message": doc.error_message,
        "updated_at": doc.updated_at.isoformat(),
    }


@router.post("/{document_id}/reindex", response_model=DocumentResponse)
def reindex_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_write_access(doc, user, membership)
    enqueue_ingestion_job(db, doc, reason="reindex")
    return DocumentResponse.model_validate(doc)


@router.post("/{document_id}/retry", response_model=DocumentResponse)
def retry_document_ingestion(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_write_access(doc, user, membership)
    enqueue_ingestion_job(db, doc, reason="retry")
    return DocumentResponse.model_validate(doc)


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_read_access(doc, user, membership)
    return DocumentResponse.model_validate(doc)


@router.patch("/{document_id}", response_model=DocumentResponse)
def update_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: DocumentUpdateRequest,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_write_access(doc, user, membership)
    doc.visibility = payload.visibility
    db.commit()
    db.refresh(doc)
    return DocumentResponse.model_validate(doc)


@router.get("/{document_id}/file")
def preview_document_file(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> Response:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_read_access(doc, user, membership)
    storage = get_storage_backend()
    if not storage.exists(doc.storage_key):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found on disk.")
    data = storage.read_bytes(doc.storage_key)
    safe_disp_name = doc.filename.replace('"', "").replace("\r", "").replace("\n", "")
    return Response(
        content=data,
        media_type=doc.mime_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe_disp_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> None:
    doc = get_document_in_workspace(db, workspace_id, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    ensure_document_write_access(doc, user, membership)
    delete_document_and_files(db, doc=doc, user_id=user.id)
