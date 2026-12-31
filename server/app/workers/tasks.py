from __future__ import annotations

import logging
import uuid

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    name="app.workers.tasks.ingest_document",
    max_retries=3,
    default_retry_delay=5,
)
def ingest_document_task(self, document_id: str, job_id: str | None = None) -> dict:
    from app.ingestion.pipeline import run_ingestion_pipeline

    try:
        return run_ingestion_pipeline(
            uuid.UUID(document_id),
            uuid.UUID(job_id) if job_id else None,
        )
    except Exception as exc:
        # Don't retry deterministic validation/unsupported errors
        if isinstance(exc, ValueError):
            raise
        if self.request.retries < self.max_retries:
            countdown = 5 * (2 ** self.request.retries)
            logger.warning(
                "Retrying ingest_document for %s (attempt %d/%d) in %ds: %s",
                document_id,
                self.request.retries + 1,
                self.max_retries,
                countdown,
                exc,
            )
            raise self.retry(exc=exc, countdown=countdown)
        raise


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> dict[str, str]:
    logger.info("Celery ping task executed")
    return {"status": "pong"}


@celery_app.task(name="app.workers.tasks.echo_add")
def echo_add(x: int, y: int) -> dict[str, int]:
    return {"x": x, "y": y, "sum": x + y}


@celery_app.task(
    bind=True,
    name="app.workers.tasks.retry_probe",
    max_retries=3,
    default_retry_delay=1,
)
def retry_probe(self, key: str, fail_times: int = 2) -> dict[str, object]:
    """Live retry/acknowledgement verification task backed by Redis/Memurai counter."""
    from app.core.redis_client import get_redis_client

    client = get_redis_client()
    attempt = int(client.incr(f"celery:probe:{key}"))
    if attempt <= fail_times:
        raise self.retry(
            exc=RuntimeError(f"Simulated transient failure on attempt {attempt}"),
            countdown=1,
        )
    return {"key": key, "attempts": attempt, "status": "recovered"}


@celery_app.task(name="app.workers.tasks.fail_probe")
def fail_probe(message: str = "intentional failure") -> None:
    raise RuntimeError(message)
