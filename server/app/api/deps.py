from __future__ import annotations

import uuid

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import ACCESS_COOKIE_NAME, decode_access_token
from app.models.document import Document
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.repositories.auth_repo import get_user_by_id
from app.repositories.workspace_repo import get_membership

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(ACCESS_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session.")

    user = get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account unavailable.")
    return user


def get_workspace_membership(
    workspace_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceMembership:
    membership = get_membership(db, workspace_id, user.id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access to this workspace is denied.")
    return membership


def require_workspace_role(min_role: str):
    required_rank = ROLE_RANK[min_role]

    def _checker(membership: WorkspaceMembership = Depends(get_workspace_membership)) -> WorkspaceMembership:
        if ROLE_RANK.get(membership.role, 0) < required_rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires workspace role '{min_role}' or higher.",
            )
        return membership

    return _checker


def ensure_document_read_access(doc: Document, user: User, membership: WorkspaceMembership) -> None:
    if doc.visibility == "restricted" and membership.role != "admin" and doc.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Document is restricted.")


def ensure_document_write_access(doc: Document, user: User, membership: WorkspaceMembership) -> None:
    if membership.role == "admin":
        return
    if membership.role == "editor" and doc.visibility == "workspace":
        return
    if membership.role == "editor" and doc.owner_id == user.id:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions for this document.")
