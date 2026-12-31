from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_membership, require_workspace_role
from app.core.database import get_db
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMembership
from app.repositories.audit_repo import record_audit_event
from app.repositories.auth_repo import get_user_by_email
from app.repositories.workspace_repo import (
    count_admins,
    create_workspace_with_owner,
    get_membership,
    get_workspace_summary,
    list_user_workspaces,
    list_workspace_members,
)
from app.schemas.workspace import (
    MemberAddRequest,
    MemberResponse,
    MemberUpdateRequest,
    WorkspaceCreate,
    WorkspaceResponse,
    WorkspaceUpdate,
)

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    ws, membership, idx = create_workspace_with_owner(db, payload.name, payload.description, user.id)
    record_audit_event(
        db,
        event_type="workspace.created",
        user_id=user.id,
        workspace_id=ws.id,
        resource_type="workspace",
        resource_id=str(ws.id),
        metadata={"name": ws.name},
    )
    db.commit()
    return WorkspaceResponse(
        id=ws.id,
        name=ws.name,
        slug=ws.slug,
        description=ws.description,
        role=membership.role,
        index_generation=idx.index_generation,
        chunk_count=idx.chunk_count,
        document_count=0,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[WorkspaceResponse]:
    return [WorkspaceResponse(**item) for item in list_user_workspaces(db, user.id)]


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
def get_workspace(
    workspace_id: uuid.UUID,
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    summary = get_workspace_summary(db, workspace_id, membership.role)
    if summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
    return WorkspaceResponse(**summary)


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdate,
    membership: WorkspaceMembership = Depends(require_workspace_role("admin")),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
    if payload.name is not None:
        ws.name = payload.name.strip()
    if payload.description is not None:
        ws.description = payload.description
    db.commit()
    return WorkspaceResponse(**get_workspace_summary(db, workspace_id, membership.role))


@router.get("/{workspace_id}/members", response_model=list[MemberResponse])
def get_members(
    workspace_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> list[MemberResponse]:
    return [MemberResponse(**m) for m in list_workspace_members(db, workspace_id)]


@router.post("/{workspace_id}/members", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def add_member(
    workspace_id: uuid.UUID,
    payload: MemberAddRequest,
    actor: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("admin")),
    db: Session = Depends(get_db),
) -> MemberResponse:
    target = get_user_by_email(db, payload.email)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User with that email not found.")
    if get_membership(db, workspace_id, target.id) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already a workspace member.")

    m = WorkspaceMembership(workspace_id=workspace_id, user_id=target.id, role=payload.role)
    db.add(m)
    record_audit_event(
        db,
        event_type="workspace.member_added",
        user_id=actor.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=str(target.id),
        metadata={"role": payload.role},
    )
    db.commit()
    db.refresh(m)
    return MemberResponse(
        id=m.id,
        user_id=target.id,
        email=target.email,
        full_name=target.full_name,
        role=m.role,
        created_at=m.created_at,
    )


@router.patch("/{workspace_id}/members/{member_user_id}", response_model=MemberResponse)
def update_member_role(
    workspace_id: uuid.UUID,
    member_user_id: uuid.UUID,
    payload: MemberUpdateRequest,
    actor: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("admin")),
    db: Session = Depends(get_db),
) -> MemberResponse:
    target_membership = get_membership(db, workspace_id, member_user_id)
    if target_membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found.")
    if target_membership.role == "admin" and payload.role != "admin" and count_admins(db, workspace_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot demote the last workspace admin.")

    target_membership.role = payload.role
    record_audit_event(
        db,
        event_type="workspace.member_role_updated",
        user_id=actor.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=str(member_user_id),
        metadata={"role": payload.role},
    )
    db.commit()
    target = db.get(User, member_user_id)
    return MemberResponse(
        id=target_membership.id,
        user_id=target.id,
        email=target.email,
        full_name=target.full_name,
        role=target_membership.role,
        created_at=target_membership.created_at,
    )


@router.delete("/{workspace_id}/members/{member_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    workspace_id: uuid.UUID,
    member_user_id: uuid.UUID,
    actor: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("admin")),
    db: Session = Depends(get_db),
) -> None:
    target_membership = get_membership(db, workspace_id, member_user_id)
    if target_membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found.")
    if target_membership.role == "admin" and count_admins(db, workspace_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot remove the last workspace admin.")

    db.delete(target_membership)
    record_audit_event(
        db,
        event_type="workspace.member_removed",
        user_id=actor.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=str(member_user_id),
    )
    db.commit()
