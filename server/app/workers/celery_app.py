"""Celery application configured for Windows (--pool=solo) and sequential GPU work.

Run on Windows:
    celery -A app.workers.celery_app worker --loglevel=info --pool=solo --concurrency=1
"""
from __future__ import annotations

from celery import Celery
from celery.signals import worker_init

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.storage_diagnostic import run_storage_diagnostic

settings = get_settings()

celery_app = Celery(
    "enterprise_rag_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    worker_concurrency=1,
    task_track_started=True,
)


@worker_init.connect
def on_worker_init(**_kwargs) -> None:
    cfg = get_settings()
    configure_logging(cfg.logs_dir, cfg.log_level, log_filename="worker.log")
    run_storage_diagnostic(cfg)
