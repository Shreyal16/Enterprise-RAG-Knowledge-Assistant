from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
import zipfile
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Response

from app.core.config import Settings, get_settings

_hasher = PasswordHasher()

ACCESS_COOKIE_NAME = "rag_access_token"
REFRESH_COOKIE_NAME = "rag_refresh_token"
CSRF_COOKIE_NAME = "rag_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf_token(cookie_token: str | None, header_token: str | None) -> bool:
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(user_id: uuid.UUID, email: str, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "type": "access",
        "jti": secrets.token_hex(16),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=cfg.jwt_access_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, cfg.jwt_secret_key, algorithm="HS256")


def create_refresh_token(user_id: uuid.UUID, settings: Settings | None = None) -> tuple[str, str, datetime]:
    cfg = settings or get_settings()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=cfg.jwt_refresh_expire_days)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": secrets.token_hex(16),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    raw = jwt.encode(payload, cfg.jwt_refresh_secret_key, algorithm="HS256")
    return raw, hash_token(raw), expires_at


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    payload = jwt.decode(token, cfg.jwt_secret_key, algorithms=["HS256"])
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type")
    return payload


def decode_refresh_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    payload = jwt.decode(token, cfg.jwt_refresh_secret_key, algorithms=["HS256"])
    if payload.get("type") != "refresh":
        raise jwt.InvalidTokenError("Invalid token type")
    return payload


def set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    settings: Settings | None = None,
) -> None:
    cfg = settings or get_settings()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        max_age=cfg.jwt_access_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        max_age=cfg.jwt_refresh_expire_days * 86400,
        path="/api/auth",
    )
    # Non-HttpOnly double-submit CSRF token readable by same-origin JS
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=generate_csrf_token(),
        httponly=False,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        max_age=cfg.jwt_refresh_expire_days * 86400,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/auth")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")


def sanitize_filename(filename: str) -> str:
    """Strip directory traversal components while keeping readable base filename."""
    name = Path(filename.replace("\\", "/")).name.strip()
    if not name or name in {".", ".."}:
        return "document"
    return name[:255]


def validate_file_content(filename: str, data: bytes, allowed_extensions: set[str], max_bytes: int) -> tuple[str, str]:
    """Validate extension, size limit, and magic-byte signature.

    Returns (normalized_extension, verified_mime_type).
    """
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).")

    ext = Path(filename).suffix.lower()
    if ext not in allowed_extensions:
        raise ValueError(f"Unsupported file extension '{ext or '(none)'}'. Allowed: {sorted(allowed_extensions)}")

    if ext == ".pdf":
        if not data[:1024].lstrip().startswith(b"%PDF-"):
            raise ValueError("Invalid PDF signature: file header does not match %PDF-.")
        return ext, "application/pdf"

    if ext in {".docx", ".pptx"}:
        if not data.startswith(b"PK\x03\x04"):
            raise ValueError(f"Invalid {ext.upper()} signature: expected OOXML zip container.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Corrupted {ext.upper()} archive.") from exc
        if ext == ".docx":
            if not any(n.startswith("word/") for n in names):
                raise ValueError("Zip archive does not contain DOCX 'word/' structure.")
            return ext, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if not any(n.startswith("ppt/") for n in names):
            raise ValueError("Zip archive does not contain PPTX 'ppt/' structure.")
        return ext, "application/vnd.openxmlformats-officedocument.presentationml.presentation"

    # TXT / Markdown: reject obvious binary/null-byte payloads and ensure decodable text
    if b"\x00" in data[:4096]:
        raise ValueError(f"Binary content rejected for text format '{ext}'.")
    try:
        data[:8192].decode("utf-8")
    except UnicodeDecodeError:
        try:
            data[:8192].decode("latin-1")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Text file '{ext}' is not valid UTF-8/Latin-1 text.") from exc

    mime = "text/markdown" if ext == ".md" else "text/plain"
    return ext, mime
