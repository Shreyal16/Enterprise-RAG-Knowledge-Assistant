"""Real Phase 2 Integration Tests — NO MOCKS.

Verifies live native Windows services:
- PostgreSQL 16 (D:\\rag\\data\\postgres) + Alembic schema + atomic workspace_index_state txn
- Qdrant v1.21.0 (D:\\rag\\data\\qdrant) shared HTTP server
- Memurai Developer Edition (D:\\rag\\data\\redis) Redis wire-compatibility
- Celery 5.5+ (--pool=solo --concurrency=1) dispatch, ack, retry recovery & failure recording
- FastAPI /api/health/summary end-to-end

Run with:
    D:\\rag\\.venv\\Scripts\\pytest.exe -m integration D:\\rag\\server\\app\\tests\\integration_local
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, PointStruct, VectorParams
from sqlalchemy import inspect, text

from app.core.config import get_settings
from app.core.database import SessionLocal, engine
from app.core.redis_client import get_redis_client
from app.main import app
from app.models.workspace import Workspace, WorkspaceIndexState
from app.workers.tasks import echo_add, fail_probe, ping, retry_probe

pytestmark = pytest.mark.integration


def test_live_postgres_schema_and_atomic_generation_txn():
    tables = set(inspect(engine).get_table_names())
    assert "workspace_index_state" in tables
    assert "document_chunks" in tables
    assert "alembic_version" in tables

    ws_id = uuid.uuid4()
    slug = f"int-test-{ws_id.hex[:8]}"
    with SessionLocal() as db:
        ws = Workspace(id=ws_id, name="Integration Test WS", slug=slug)
        state = WorkspaceIndexState(workspace_id=ws_id, index_generation=0, chunk_count=0)
        db.add_all([ws, state])
        db.commit()

    try:
        # Increment generation & verify rollback leaves it untouched
        with SessionLocal() as db:
            st = db.get(WorkspaceIndexState, ws_id)
            assert st is not None and st.index_generation == 0
            st.index_generation += 1
            db.flush()
            db.rollback()

        with SessionLocal() as db:
            assert db.get(WorkspaceIndexState, ws_id).index_generation == 0

        # Committed increment persists
        with SessionLocal() as db:
            db.execute(
                text(
                    "UPDATE workspace_index_state SET index_generation = index_generation + 1, "
                    "chunk_count = 2 WHERE workspace_id = :ws"
                ),
                {"ws": ws_id},
            )
            db.commit()

        with SessionLocal() as db:
            refreshed = db.get(WorkspaceIndexState, ws_id)
            assert refreshed.index_generation == 1
            assert refreshed.chunk_count == 2
    finally:
        with SessionLocal() as db:
            ws = db.get(Workspace, ws_id)
            if ws:
                db.delete(ws)
                db.commit()


def test_live_qdrant_upsert_filter_and_cleanup():
    cfg = get_settings()
    client = QdrantClient(host=cfg.qdrant_host, port=cfg.qdrant_port, timeout=5.0)
    col = f"phase2_probe_{uuid.uuid4().hex[:8]}"
    ws_a = str(uuid.uuid4())
    ws_b = str(uuid.uuid4())
    try:
        client.create_collection(
            collection_name=col,
            vectors_config=VectorParams(size=4, distance=Distance.COSINE),
        )
        client.upsert(
            collection_name=col,
            wait=True,
            points=[
                PointStruct(id=1, vector=[1.0, 0.0, 0.0, 0.0], payload={"workspace_id": ws_a, "page": 1}),
                PointStruct(id=2, vector=[0.9, 0.1, 0.0, 0.0], payload={"workspace_id": ws_b, "page": 2}),
            ],
        )
        hits = client.query_points(
            collection_name=col,
            query=[1.0, 0.0, 0.0, 0.0],
            query_filter=Filter(
                must=[FieldCondition(key="workspace_id", match=MatchValue(value=ws_a))]
            ),
            limit=5,
        ).points
        assert len(hits) == 1
        assert hits[0].id == 1
        assert hits[0].payload["workspace_id"] == ws_a
        assert Path(cfg.qdrant_data_dir).exists()
    finally:
        if client.collection_exists(col):
            client.delete_collection(col)


def test_live_memurai_redis_protocol_and_persistence_dir():
    cfg = get_settings()
    r = get_redis_client()
    assert r.ping() is True
    test_key = f"phase2:probe:{uuid.uuid4().hex[:8]}"
    r.set(test_key, "ok", ex=30)
    assert r.get(test_key) == "ok"
    r.delete(test_key)
    info = r.info("server")
    assert "redis_version" in info or "memurai_version" in info
    config_dir = r.config_get("dir").get("dir", "")
    assert config_dir.upper().startswith("D:"), f"Memurai dir not on D: -> {config_dir}"
    assert Path(cfg.redis_data_dir).exists()


def test_live_celery_dispatch_retry_and_failure_with_memurai():
    """Requires a live Celery 5.5+ (--pool=solo --concurrency=1) worker running against Memurai."""
    # 1. Dispatch + consume + ack + result backend
    pong = ping.delay().get(timeout=15)
    assert pong == {"status": "pong"}

    calc = echo_add.delay(19, 23).get(timeout=15)
    assert calc == {"x": 19, "y": 23, "sum": 42}

    # 2. Retry recovery (fails twice, succeeds on attempt 3)
    probe_key = uuid.uuid4().hex[:8]
    r = get_redis_client()
    r.delete(f"celery:probe:{probe_key}")
    recovered = retry_probe.delay(probe_key, fail_times=2).get(timeout=25)
    assert recovered == {"key": probe_key, "attempts": 3, "status": "recovered"}
    r.delete(f"celery:probe:{probe_key}")

    # 3. Permanent failure properly recorded
    failed_res = fail_probe.delay("expected failure probe")
    with pytest.raises(RuntimeError, match="expected failure probe"):
        failed_res.get(timeout=15)
    assert failed_res.state == "FAILURE"


def test_live_fastapi_health_summary_all_ok():
    with TestClient(app) as client:
        resp = client.get("/api/health/summary")
        assert resp.status_code == 200
        body = resp.json()
        assert body["storage_all_on_required_drive"] is True
        assert body["status"] == "ok", f"Unhealthy components: {body['components']}"
        services = {c["service"]: c["status"] for c in body["components"]}
        for required in ("api", "postgres", "redis", "qdrant", "ollama", "llm_model", "embedding_model"):
            assert services.get(required) == "ok", f"{required} was {services.get(required)}"
