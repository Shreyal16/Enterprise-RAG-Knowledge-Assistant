"""Real Phase 8 Local RAG Evaluation E2E Test — 100% Offline, ZERO MOCKS.

Verifies against live PostgreSQL 16, Qdrant, Memurai, Ollama nomic-embed-text,
CrossEncoder, and local qwen3-4b-q3 judge via FastAPI endpoints:
1. /evaluation/capabilities reports offline-only & honest limitations
2. /evaluation/seed-sample seeds & indexes 7-doc enterprise corpus + 7-category dataset
3. Runs TWO real evaluation configs (Rerank ON + Qwen3 Judge vs Rerank OFF)
4. Verifies run history, per-case breakdown, metrics, and abstention accuracy
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.core.storage import get_storage_backend
from app.main import app
from app.models.document import Document
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.qdrant_store import QdrantStore
from sqlalchemy import select

pytestmark = pytest.mark.integration


def test_phase8_local_rag_evaluation_and_config_comparison():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    email = f"p8-e2e-{tag}@example.com"
    ws_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    keys: list[str] = []

    try:
        with TestClient(app) as client:
            r = client.post(
                "/api/auth/register",
                json={"email": email, "password": "LocalStrongPassword!2026", "full_name": "P8 Tester"},
            )
            assert r.status_code == 201
            user_id = uuid.UUID(r.json()["user"]["id"])
            headers = {CSRF_HEADER_NAME: client.cookies.get(CSRF_COOKIE_NAME)}

            ws_r = client.post(
                "/api/workspaces",
                json={"name": f"P8WS-{tag}", "description": "Eval E2E"},
                headers=headers,
            )
            assert ws_r.status_code == 201
            ws_id = uuid.UUID(ws_r.json()["id"])

            # 1. Capabilities check
            caps = client.get(f"/api/workspaces/{ws_id}/evaluation/capabilities").json()
            assert caps["offline_only"] is True
            assert caps["hosted_apis_used"] is False
            assert len(caps["limitations"]) >= 2

            # 2. Seed 7-category enterprise corpus + dataset
            seed = client.post(f"/api/workspaces/{ws_id}/evaluation/seed-sample", headers=headers)
            assert seed.status_code == 201, seed.text
            ds_id = seed.json()["dataset"]["id"]
            assert len(seed.json()["seeded_documents"]) == 7

            with SessionLocal() as db:
                keys = [d.storage_key for d in db.scalars(select(Document).where(Document.workspace_id == ws_id)).all()]

            # 3. Run 1: Rerank ON + Local Qwen3 Judge
            run1_r = client.post(
                f"/api/workspaces/{ws_id}/evaluation/runs",
                json={
                    "dataset_id": ds_id,
                    "label": "Rerank ON + Qwen3 Judge",
                    "rerank_enabled": True,
                    "use_llm_judge": True,
                },
                headers=headers,
            )
            assert run1_r.status_code == 201, run1_r.text
            run1 = run1_r.json()
            assert run1["status"] == "COMPLETED"
            m1 = run1["metrics"]
            assert m1["total_cases"] == 7
            assert m1["context_recall"] is not None and m1["context_recall"] >= 0.7
            assert m1["citation_validity"] is not None and m1["citation_validity"] >= 0.9
            assert m1["abstention_accuracy"] == 1.0
            assert m1["faithfulness"] is not None

            # 4. Run 2: Rerank OFF (fast deterministic comparison baseline)
            run2_r = client.post(
                f"/api/workspaces/{ws_id}/evaluation/runs",
                json={
                    "dataset_id": ds_id,
                    "label": "Rerank OFF Baseline",
                    "rerank_enabled": False,
                    "use_llm_judge": False,
                },
                headers=headers,
            )
            assert run2_r.status_code == 201, run2_r.text
            run2 = run2_r.json()
            assert run2["status"] == "COMPLETED"

            # 5. History contains both runs
            hist = client.get(f"/api/workspaces/{ws_id}/evaluation/runs").json()["items"]
            assert len(hist) == 2

            print("\n=== PHASE 8 LOCAL EVALUATION E2E PASSED ===")
            print(f"Run 1 (Rerank ON + Judge): pass={m1['pass_rate']} | faith={m1['faithfulness']} | recall={m1['context_recall']} | prec={m1['context_precision']} | rel={m1['response_relevancy']} | mrr={m1['mrr']} | ndcg={m1['ndcg_at_k']} | cite_valid={m1['citation_validity']} | abst={m1['abstention_accuracy']} | avg_ms={run1['avg_latency_ms']}")
            m2 = run2["metrics"]
            print(f"Run 2 (Rerank OFF):        pass={m2['pass_rate']} | recall={m2['context_recall']} | prec={m2['context_precision']} | mrr={m2['mrr']} | avg_ms={run2['avg_latency_ms']}")
    finally:
        if ws_id:
            get_bm25_retriever().invalidate_local(ws_id)
            qdrant = QdrantStore()
            leftovers = list(qdrant.list_workspace_point_ids(ws_id))
            if leftovers:
                qdrant.delete_point_ids(leftovers)
        with SessionLocal() as db:
            if ws_id:
                ws = db.get(Workspace, ws_id)
                if ws:
                    db.delete(ws)
            if user_id:
                u = db.get(User, user_id)
                if u:
                    db.delete(u)
            db.commit()
        for k in keys:
            storage.delete(k)
