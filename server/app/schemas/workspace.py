from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

WorkspaceRole = Literal["admin", "editor", "viewer"]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class WorkspaceResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    role: WorkspaceRole
    index_generation: int = 0
    chunk_count: int = 0
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class MemberAddRequest(BaseModel):
    email: EmailStr
    role: WorkspaceRole = "viewer"


class MemberUpdateRequest(BaseModel):
    role: WorkspaceRole


class MemberResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: WorkspaceRole
    created_at: datetime
