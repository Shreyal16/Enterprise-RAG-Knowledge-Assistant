from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import RefreshToken, User


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.execute(select(User).where(User.email == email.lower().strip())).scalar_one_or_none()


def get_user_by_id(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def create_user(db: Session, email: str, password_hash: str, full_name: str) -> User:
    user = User(email=email.lower().strip(), password_hash=password_hash, full_name=full_name.strip())
    db.add(user)
    db.flush()
    return user


def store_refresh_token(db: Session, user_id: uuid.UUID, token_hash: str, expires_at: datetime) -> RefreshToken:
    rec = RefreshToken(user_id=user_id, token_hash=token_hash, expires_at=expires_at)
    db.add(rec)
    db.flush()
    return rec


def get_active_refresh_token(db: Session, token_hash: str) -> RefreshToken | None:
    rec = db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash)).scalar_one_or_none()
    if rec is None or rec.revoked_at is not None:
        return None
    exp = rec.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < datetime.now(timezone.utc):
        return None
    return rec


def revoke_refresh_token(db: Session, token: RefreshToken) -> None:
    token.revoked_at = datetime.now(timezone.utc)
    db.flush()
