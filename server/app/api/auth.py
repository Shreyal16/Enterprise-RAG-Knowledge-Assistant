from __future__ import annotations

import uuid

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.security import (
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
    hash_password,
    hash_token,
    set_auth_cookies,
    verify_password,
)
from app.models.user import User
from app.repositories.audit_repo import record_audit_event
from app.repositories.auth_repo import (
    create_user,
    get_active_refresh_token,
    get_user_by_email,
    get_user_by_id,
    revoke_refresh_token,
    store_refresh_token,
)
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, UserResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    if get_user_by_email(db, payload.email) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")

    user = create_user(
        db,
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
    )
    access = create_access_token(user.id, user.email)
    refresh, refresh_hash, expires_at = create_refresh_token(user.id)
    store_refresh_token(db, user.id, refresh_hash, expires_at)
    record_audit_event(db, event_type="auth.register", user_id=user.id, resource_type="user", resource_id=str(user.id))
    db.commit()
    db.refresh(user)

    set_auth_cookies(response, access, refresh)
    return AuthResponse(user=UserResponse.model_validate(user), message="Registration successful")


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    user = get_user_by_email(db, payload.email)
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")

    access = create_access_token(user.id, user.email)
    refresh, refresh_hash, expires_at = create_refresh_token(user.id)
    store_refresh_token(db, user.id, refresh_hash, expires_at)
    record_audit_event(db, event_type="auth.login", user_id=user.id, resource_type="user", resource_id=str(user.id))
    db.commit()

    set_auth_cookies(response, access, refresh)
    return AuthResponse(user=UserResponse.model_validate(user), message="Signed in")


@router.post("/refresh", response_model=AuthResponse)
def refresh_session(request: Request, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token missing.")
    try:
        payload = decode_refresh_token(raw_refresh)
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

    rec = get_active_refresh_token(db, hash_token(raw_refresh))
    if rec is None or rec.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked or invalid.")

    user = get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User unavailable.")

    # Rotate refresh token
    revoke_refresh_token(db, rec)
    access = create_access_token(user.id, user.email)
    new_refresh, new_hash, expires_at = create_refresh_token(user.id)
    store_refresh_token(db, user.id, new_hash, expires_at)
    db.commit()

    set_auth_cookies(response, access, new_refresh)
    return AuthResponse(user=UserResponse.model_validate(user), message="Session refreshed")


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_refresh:
        rec = get_active_refresh_token(db, hash_token(raw_refresh))
        if rec is not None:
            revoke_refresh_token(db, rec)
            record_audit_event(db, event_type="auth.logout", user_id=rec.user_id, resource_type="user", resource_id=str(rec.user_id))
            db.commit()
    clear_auth_cookies(response)
    return {"message": "Signed out"}


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(user)
