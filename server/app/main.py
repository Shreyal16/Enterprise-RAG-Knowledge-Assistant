from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.analytics import router as analytics_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.documents import router as documents_router
from app.api.evaluation import router as evaluation_router
from app.api.health import router as health_router
from app.api.rag import router as rag_router
from app.api.workspaces import router as workspaces_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    REFRESH_COOKIE_NAME,
    verify_csrf_token,
)
from app.core.storage_diagnostic import run_storage_diagnostic

CSRF_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
CSRF_EXEMPT_PATHS = {"/api/auth/login", "/api/auth/register"}

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_settings()
    configure_logging(cfg.logs_dir, cfg.log_level, log_filename="app.log")
    logger.info("Starting %s (%s)", cfg.app_name, cfg.app_env)
    app.state.storage_diagnostic = run_storage_diagnostic(cfg)
    yield
    logger.info("Shutting down %s", cfg.app_name)


def create_app() -> FastAPI:
    cfg = get_settings()
    app = FastAPI(
        title=cfg.app_name,
        version="0.2.0",
        description="100% local Enterprise AI Knowledge Assistant (Advanced RAG)",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def csrf_protection_middleware(request: Request, call_next):
        if (
            request.method not in CSRF_SAFE_METHODS
            and request.url.path.startswith("/api/")
            and request.url.path not in CSRF_EXEMPT_PATHS
        ):
            has_auth_cookie = (
                ACCESS_COOKIE_NAME in request.cookies
                or REFRESH_COOKIE_NAME in request.cookies
            )
            if has_auth_cookie:
                origin = request.headers.get("Origin")
                if origin and origin not in cfg.cors_origin_list:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF origin validation failed."},
                    )
                cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
                header_token = request.headers.get(CSRF_HEADER_NAME)
                if not verify_csrf_token(cookie_token, header_token):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF token missing or invalid."},
                    )
        return await call_next(request)

    @app.middleware("http")
    async def add_request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
        # Hardened browser security headers
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception):
        logger.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error. Check local server logs on D: drive."},
        )

    app.include_router(health_router, prefix="/api")
    app.include_router(auth_router, prefix="/api")
    app.include_router(workspaces_router, prefix="/api")
    app.include_router(documents_router, prefix="/api")
    app.include_router(rag_router, prefix="/api")
    app.include_router(chat_router, prefix="/api")
    app.include_router(evaluation_router, prefix="/api")
    app.include_router(analytics_router, prefix="/api")
    return app


app = create_app()
