from __future__ import annotations

import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceIndexState, WorkspaceMembership


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    return f"{base[:60]}-{uuid.uuid4().hex[:6]}"


def create_workspace_with_owner(
    db: Session, name: str, description: str | None, owner_id: uuid.UUID
) -> tuple[Workspace, WorkspaceMembership, WorkspaceIndexState]:
    ws = Workspace(name=name.strip(), slug=_slugify(name), description=description, created_by=owner_id)
    db.add(ws)
    db.flush()

    membership = WorkspaceMembership(workspace_id=ws.id, user_id=owner_id, role="admin")
    index_state = WorkspaceIndexState(workspace_id=ws.id, index_generation=0, chunk_count=0)
    db.add_all([membership, index_state])
    db.flush()
    return ws, membership, index_state


def get_membership(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMembership | None:
    return db.execute(
        select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
        )
    ).scalar_one_or_none()


def list_user_workspaces(db: Session, user_id: uuid.UUID) -> list[dict]:
    rows = db.execute(
        select(Workspace, WorkspaceMembership.role, WorkspaceIndexState)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .outerjoin(WorkspaceIndexState, WorkspaceIndexState.workspace_id == Workspace.id)
        .where(WorkspaceMembership.user_id == user_id)
        .order_by(Workspace.created_at.desc())
    ).all()

    doc_counts = dict(
        db.execute(
            select(Document.workspace_id, func.count(Document.id))
            .where(Document.workspace_id.in_([r[0].id for r in rows]))
            .group_by(Document.workspace_id)
        ).all()
    ) if rows else {}

    out = []
    for ws, role, idx in rows:
        out.append(
            {
                "id": ws.id,
                "name": ws.name,
                "slug": ws.slug,
                "description": ws.description,
                "role": role,
                "index_generation": idx.index_generation if idx else 0,
                "chunk_count": idx.chunk_count if idx else 0,
                "document_count": int(doc_counts.get(ws.id, 0)),
                "created_at": ws.created_at,
                "updated_at": ws.updated_at,
            }
        )
    return out


def get_workspace_summary(db: Session, workspace_id: uuid.UUID, role: str) -> dict | None:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        return None
    idx = db.get(WorkspaceIndexState, workspace_id)
    doc_count = db.execute(
        select(func.count(Document.id)).where(Document.workspace_id == workspace_id)
    ).scalar_one()
    return {
        "id": ws.id,
        "name": ws.name,
        "slug": ws.slug,
        "description": ws.description,
        "role": role,
        "index_generation": idx.index_generation if idx else 0,
        "chunk_count": idx.chunk_count if idx else 0,
        "document_count": int(doc_count),
        "created_at": ws.created_at,
        "updated_at": ws.updated_at,
    }


def list_workspace_members(db: Session, workspace_id: uuid.UUID) -> list[dict]:
    rows = db.execute(
        select(WorkspaceMembership, User)
        .join(User, User.id == WorkspaceMembership.user_id)
        .where(WorkspaceMembership.workspace_id == workspace_id)
        .order_by(WorkspaceMembership.created_at.asc())
    ).all()
    return [
        {
            "id": m.id,
            "user_id": u.id,
            "email": u.email,
            "full_name": u.full_name,
            "role": m.role,
            "created_at": m.created_at,
        }
        for m, u in rows
    ]


def count_admins(db: Session, workspace_id: uuid.UUID) -> int:
    return int(
        db.execute(
            select(func.count(WorkspaceMembership.id)).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.role == "admin",
            )
        ).scalar_one()
    )
