from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

DocumentVisibility = Literal["workspace", "restricted"]


class DocumentResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    owner_id: uuid.UUID | None
    filename: str
    mime_type: str
    file_size: int
    sha256: str
    page_count: int | None
    visibility: DocumentVisibility
    status: str
    progress_pct: int
    error_message: str | None
    active_version: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    page: int
    page_size: int


class DocumentUploadItemResult(BaseModel):
    filename: str
    status: Literal["uploaded", "duplicate", "rejected"]
    detail: str | None = None
    document: DocumentResponse | None = None


class DocumentUploadResponse(BaseModel):
    results: list[DocumentUploadItemResult]
    uploaded_count: int
    duplicate_count: int
    rejected_count: int


class DocumentUpdateRequest(BaseModel):
    visibility: DocumentVisibility
