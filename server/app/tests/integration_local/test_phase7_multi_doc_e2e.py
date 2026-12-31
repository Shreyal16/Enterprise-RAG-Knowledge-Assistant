"""Comprehensive Phase 7 Multi-Document Reasoning Offline E2E Test (ZERO MOCKS).

Tests live against PostgreSQL 16, Qdrant, Memurai, Ollama nomic-embed-text,
CUDA CrossEncoder, and local qwen3-4b-q3 via FastAPI SSE:
1. Version diff (2024 vs 2025 vs 2026 handbooks -> version_change, NOT contradiction)
2. Unrelated metrics sharing generic units ("days") produce ZERO false differences
3. Genuine simultaneous contradiction (2026-01-01 timeout 30s vs 60s -> potential_contradiction)
4. Missing year (2027) + unindexed FAILED doc -> honest 5-stage partial coverage
5. User-selected document_ids scope
6. Unanswerable multi-doc question -> abstained=True, supported_documents=[]
7. Restricted document RBAC across ALL 4 roles: Owner, Admin, non-owner Editor, Viewer
   (even when Editor/Viewer supply the restricted document's exact UUID in document_ids!)
"""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import run_ingestion_pipeline
from app.main import app
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.document_repo import create_document_record

pytestmark = pytest.mark.integration


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _ingest_md(
    ws_id: uuid.UUID,
    owner_id: uuid.UUID,
    filename: str,
    text: str,
    *,
    visibility: str = "workspace",
    mark_failed: bool = False,
) -> tuple[uuid.UUID, str]:
    storage = get_storage_backend()
    data = text.encode("utf-8")
    doc_id = uuid.uuid4()
    key = build_storage_key(str(ws_id), str(doc_id), 1, ".md")
    storage.save_bytes(key, data, content_type="text/markdown")
    with SessionLocal() as db:
        doc = create_document_record(
            db,
            doc_id=doc_id,
            workspace_id=ws_id,
            owner_id=owner_id,
            filename=filename,
            storage_key=key,
            mime_type="text/markdown",
            file_size=len(data),
            sha256=compute_sha256(data),
            visibility=visibility,
        )
        if mark_failed:
            doc.status = "FAILED"
            doc.error_message = "Simulated ingestion failure"
        db.commit()
    if not mark_failed:
        res = run_ingestion_pipeline(doc_id)
        assert res["status"] == "INDEXED"
    return doc_id, key


def _register_and_headers(client: TestClient, email: str, name: str) -> tuple[uuid.UUID, dict[str, str]]:
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": "LocalStrongPassword!2026", "full_name": name},
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["user"]["id"]), {CSRF_HEADER_NAME: client.cookies.get(CSRF_COOKIE_NAME)}


def _ask(client: TestClient, ws_id: uuid.UUID, headers: dict[str, str], payload: dict) -> dict[str, dict]:
    cr = client.post(f"/api/workspaces/{ws_id}/conversations", json={}, headers=headers)
    assert cr.status_code == 201
    cid = cr.json()["id"]
    with client.stream(
        "POST",
        f"/api/workspaces/{ws_id}/conversations/{cid}/messages/stream",
        json=payload,
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        raw = resp.read().decode("utf-8")
    by_name: dict[str, dict] = {}
    for name, data in _parse_sse(raw):
        by_name[name] = data
    return by_name


def test_phase7_comprehensive_multidoc_conflicts_coverage_and_rbac():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id: uuid.UUID | None = None
    user_ids: list[uuid.UUID] = []
    keys: list[str] = []

    try:
        with (
            TestClient(app) as admin_c,
            TestClient(app) as owner_editor_c,
            TestClient(app) as other_editor_c,
            TestClient(app) as viewer_c,
        ):
            admin_id, admin_h = _register_and_headers(admin_c, f"p7f-adm-{tag}@example.com", "Admin")
            owner_ed_id, owner_ed_h = _register_and_headers(owner_editor_c, f"p7f-oed-{tag}@example.com", "OwnerEditor")
            other_ed_id, other_ed_h = _register_and_headers(other_editor_c, f"p7f-eed-{tag}@example.com", "OtherEditor")
            viewer_id, viewer_h = _register_and_headers(viewer_c, f"p7f-vw-{tag}@example.com", "Viewer")
            user_ids = [admin_id, owner_ed_id, other_ed_id, viewer_id]

            ws_r = admin_c.post("/api/workspaces", json={"name": f"P7Full-{tag}", "description": "Gate"}, headers=admin_h)
            assert ws_r.status_code == 201
            ws_id = uuid.UUID(ws_r.json()["id"])

            for email, role in [
                (f"p7f-oed-{tag}@example.com", "editor"),
                (f"p7f-eed-{tag}@example.com", "editor"),
                (f"p7f-vw-{tag}@example.com", "viewer"),
            ]:
                mr = admin_c.post(f"/api/workspaces/{ws_id}/members", json={"email": email, "role": role}, headers=admin_h)
                assert mr.status_code in (200, 201), mr.text

            # Versioned handbooks (2024 vs 2025 vs 2026)
            d24_id, k = _ingest_md(ws_id, admin_id, "handbook_2024.md", "# Leave 2024\n\nEffective 2024-01-01. Full-time employees receive 15 days of annual vacation leave. Carryover limit is 5 days.")
            keys.append(k)
            d25_id, k = _ingest_md(ws_id, admin_id, "handbook_2025.md", "# Leave 2025\n\nEffective 2025-01-01. Full-time employees receive 20 days of annual vacation leave. Carryover limit is 7 days.")
            keys.append(k)
            d26_id, k = _ingest_md(ws_id, admin_id, "handbook_2026.md", "# Leave 2026\n\nEffective 2026-01-01. Full-time employees receive 22 days of annual vacation leave. Carryover limit is 10 days.")
            keys.append(k)

            # Simultaneous contradictory technical specs (both effective 2026-01-01!)
            s1_id, k = _ingest_md(ws_id, admin_id, "api_spec_a_2026.md", "# API Spec A\n\nEffective 2026-01-01. Default API request timeout is 30 seconds.")
            keys.append(k)
            s2_id, k = _ingest_md(ws_id, admin_id, "api_spec_b_2026.md", "# API Spec B\n\nEffective 2026-01-01. Default API request timeout is 60 seconds.")
            keys.append(k)

            # Unindexed (FAILED) doc
            _fail_id, k = _ingest_md(ws_id, admin_id, "draft_policy_2026.md", "Pending draft", mark_failed=True)
            keys.append(k)

            # Restricted doc owned by owner_editor
            sec_id, k = _ingest_md(
                ws_id,
                owner_ed_id,
                "exec_secret_2026.md",
                "# Executive Memo 2026\n\nEffective 2026-01-01. Executive sabbatical leave is 45 days. Code SECRET-OMEGA-99.",
                visibility="restricted",
            )
            keys.append(k)

            # 1. Version diff + missing 2027 year + unindexed doc -> version_change (NOT contradiction) & partial coverage
            out1 = _ask(
                viewer_c,
                ws_id,
                viewer_h,
                {
                    "question": "Compare the annual vacation leave in the 2024, 2025, 2026 and 2027 handbooks.",
                    "reasoning_mode": "multi",
                },
            )
            rsn1 = out1["reasoning"]
            diffs1 = rsn1["potential_numeric_differences"]
            assert any(d["classification"] == "version_change" and d["metric_key"] == "annual_vacation_leave" for d in diffs1)
            assert all(d["classification"] == "version_change" for d in diffs1)
            assert "2027" in rsn1["coverage"]["missing_years"]
            assert "draft_policy_2026.md" in rsn1["coverage"]["unindexed_documents"]
            assert rsn1["coverage"]["coverage_complete"] is False
            # Restricted doc must NEVER appear
            assert "exec_secret_2026.md" not in rsn1["coverage"]["retrieved_documents"]

            # 2. Genuine contradiction with explicit user-selected scope (api_spec_a vs api_spec_b)
            out2 = _ask(
                viewer_c,
                ws_id,
                viewer_h,
                {
                    "question": "Identify contradictions in the API request timeout.",
                    "reasoning_mode": "multi",
                    "document_ids": [str(s1_id), str(s2_id)],
                },
            )
            rsn2 = out2["reasoning"]
            assert rsn2["intent"] == "conflict_detection"
            assert rsn2["coverage"]["explicit_scope_used"] is True
            assert set(rsn2["coverage"]["retrieved_documents"]) == {"api_spec_a_2026.md", "api_spec_b_2026.md"}
            diffs2 = rsn2["potential_numeric_differences"]
            assert any(d["classification"] == "potential_contradiction" and d["metric_key"] == "api_timeout" for d in diffs2)
            assert "30" in out2["citations"]["cleaned_answer"] and "60" in out2["citations"]["cleaned_answer"]

            # 3. Unanswerable multi-doc question -> abstained & supported=[]
            out3 = _ask(
                viewer_c,
                ws_id,
                viewer_h,
                {
                    "question": "Compare Project Mars Colony launch codes across the 2024 and 2025 handbooks.",
                    "reasoning_mode": "multi",
                },
            )
            assert out3["citations"]["abstained"] is True
            assert out3["reasoning"]["coverage"]["supported_documents"] == []
            assert out3["reasoning"]["coverage"]["coverage_complete"] is False

            # 4. Restricted doc RBAC across ALL 4 roles (even passing raw UUID in document_ids!)
            rbac_q = {
                "question": "Compare SECRET-OMEGA-99 sabbatical leave in 2026.",
                "reasoning_mode": "multi",
                "document_ids": [str(sec_id), str(d26_id)],
            }
            # Owner (editor who owns it) -> ALLOWED
            out_owner = _ask(owner_editor_c, ws_id, owner_ed_h, rbac_q)
            assert "exec_secret_2026.md" in out_owner["reasoning"]["coverage"]["retrieved_documents"]
            assert "45" in out_owner["citations"]["cleaned_answer"]

            # Admin -> ALLOWED
            out_admin = _ask(admin_c, ws_id, admin_h, rbac_q)
            assert "exec_secret_2026.md" in out_admin["reasoning"]["coverage"]["retrieved_documents"]

            # Non-owner Editor -> BLOCKED (no secret filename, no 45 days, no SECRET-OMEGA-99!)
            out_other_ed = _ask(other_editor_c, ws_id, other_ed_h, rbac_q)
            assert "exec_secret_2026.md" not in json.dumps(out_other_ed)
            assert "45" not in out_other_ed["citations"]["cleaned_answer"]

            # Viewer -> BLOCKED
            out_viewer = _ask(viewer_c, ws_id, viewer_h, rbac_q)
            assert "exec_secret_2026.md" not in json.dumps(out_viewer)
            assert "45" not in out_viewer["citations"]["cleaned_answer"]

            print("\n=== PHASE 7 COMPREHENSIVE GATE E2E PASSED ===")
            print(f"1. Version diff + 2027 missing + failed doc: diffs={len(diffs1)}, coverage_complete={rsn1['coverage']['coverage_complete']}")
            print(f"2. Genuine contradiction (scoped): {[d['classification'] + ':' + d['metric_key'] for d in diffs2]}")
            print(f"3. Unanswerable abstained: {out3['citations']['abstained']}, supported={out3['reasoning']['coverage']['supported_documents']}")
            print("4. RBAC 4-role matrix: Owner=ALLOW, Admin=ALLOW, NonOwnerEditor=BLOCK, Viewer=BLOCK")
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
            for uid in user_ids:
                u = db.get(User, uid)
                if u:
                    db.delete(u)
            db.commit()
        for k in keys:
            storage.delete(k)
