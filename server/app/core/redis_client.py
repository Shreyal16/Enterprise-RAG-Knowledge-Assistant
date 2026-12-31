from __future__ import annotations

import json
import logging
from typing import Any

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

BM25_GEN_KEY_PREFIX = "bm25:gen:"
BM25_INVALIDATE_CHANNEL = "bm25:invalidate"

_client: redis.Redis | None = None


def get_redis_client() -> redis.Redis:
    global _client
    if _client is None:
        settings = get_settings()
        _client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
    return _client


def check_redis_health() -> tuple[bool, str | None]:
    try:
        ok = bool(get_redis_client().ping())
        return ok, None if ok else "PING returned falsy"
    except Exception as exc:
        return False, str(exc)


def publish_workspace_index_generation(workspace_id: str, generation: int) -> bool:
    """Best-effort fast invalidation hint AFTER PostgreSQL transaction commits.

    PostgreSQL `workspace_index_state.index_generation` remains the durable authority.
    """
    try:
        client = get_redis_client()
        key = f"{BM25_GEN_KEY_PREFIX}{workspace_id}"
        pipe = client.pipeline(transaction=False)
        pipe.set(key, str(generation))
        pipe.publish(
            BM25_INVALIDATE_CHANNEL,
            json.dumps({"workspace_id": workspace_id, "generation": generation}),
        )
        pipe.execute()
        return True
    except Exception as exc:
        logger.warning(
            "Redis BM25 invalidation broadcast failed (PostgreSQL remains authoritative): %s",
            exc,
            extra={"extra_fields": {"workspace_id": workspace_id, "generation": generation}},
        )
        return False


def get_cached_workspace_generation(workspace_id: str) -> int | None:
    try:
        raw = get_redis_client().get(f"{BM25_GEN_KEY_PREFIX}{workspace_id}")
        return int(raw) if raw is not None else None
    except Exception:
        return None


def set_cached_workspace_generation(workspace_id: str, generation: int) -> None:
    try:
        get_redis_client().set(f"{BM25_GEN_KEY_PREFIX}{workspace_id}", str(generation))
    except Exception:
        pass
