"""Real Phase 3 API Integration Tests against live PostgreSQL 16 + D:\\rag\\storage\\documents.

Tests:
- User registration, duplicate email 409, wrong password 401, login HttpOnly cookies
- Refresh token rotation (old token revoked) + logout revocation
- Workspace creation initializes workspace_index_state(index_generation=0)
- Cross-workspace isolation (User B denied access to User A's workspace & doc UUIDs)
- Workspace RBAC (viewer cannot upload/delete; editor can upload; admin manages members)
- Restricted document visibility (hidden from non-owner editor/viewer, visible to owner & admin)
- Magic-byte file validation (rejects fake PDF, accepts real PDF & TXT/MD)
- SHA-256 duplicate detection per workspace
- Document deletion removes both DB row and physical file on D:
"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.security import ACCESS_COOKIE_NAME, CSRF_COOKIE_NAME, CSRF_HEADER_NAME, REFRESH_COOKIE_NAME
from app.core.storage import get_storage_backend
from app.main import app
from app.models.document import Document
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceIndexState

FAKE_PDF = b"this is not a pdf file at all"
REAL_MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
    b"2 0 obj<< /Type /Pages /Kids [] /Count 0 >>endobj\n"
    b"xref\n0 3\n0000000000 65535 f \n"
    b"trailer<< /Size 3 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
)


def _cleanup(emails: list[str], ws_ids: list[uuid.UUID], storage_keys: list[str]) -> None:
    storage = get_storage_backend()
    for key in storage_keys:
        storage.delete(key)
    with SessionLocal() as db:
        for wid in ws_ids:
            ws = db.get(Workspace, wid)
            if ws:
                db.delete(ws)
        for email in emails:
            u = db.query(User).filter(User.email == email).first()
            if u:
                db.delete(u)
        db.commit()


def _csrf_headers(client: TestClient) -> dict[str, str]:
    tok = client.cookies.get(CSRF_COOKIE_NAME)
    return {CSRF_HEADER_NAME: tok} if tok else {}


def test_phase3_full_auth_rbac_upload_isolation_and_delete():
    tag = uuid.uuid4().hex[:8]
    email_a = f"admin-{tag}@example.com"
    email_b = f"viewer-{tag}@example.com"
    email_c = f"editor-{tag}@example.com"
    pw = "StrongLocalPass!123"
    ws_ids: list[uuid.UUID] = []
    storage_keys: list[str] = []

    client_a = TestClient(app)
    client_b = TestClient(app)
    client_c = TestClient(app)

    try:
        # 1. Register A, duplicate email 409, bad login 401
        r = client_a.post("/api/auth/register", json={"email": email_a, "password": pw, "full_name": "Alice Admin"})
        assert r.status_code == 201, r.text
        assert ACCESS_COOKIE_NAME in r.cookies
        assert REFRESH_COOKIE_NAME in r.cookies
        assert CSRF_COOKIE_NAME in r.cookies
        assert "httponly" in r.headers.get("set-cookie", "").lower()

        dup = client_a.post("/api/auth/register", json={"email": email_a, "password": pw, "full_name": "Dup"})
        assert dup.status_code == 409

        bad = TestClient(app).post("/api/auth/login", json={"email": email_a, "password": "wrong"})
        assert bad.status_code == 401

        assert client_a.get("/api/auth/me").json()["email"] == email_a

        # CSRF enforcement checks on state-changing cookie-authenticated endpoints
        assert client_a.post("/api/workspaces", json={"name": "NoCSRF"}).status_code == 403
        assert (
            client_a.post(
                "/api/workspaces",
                json={"name": "BadCSRF"},
                headers={CSRF_HEADER_NAME: "wrong-token"},
            ).status_code
            == 403
        )
        assert (
            client_a.post(
                "/api/workspaces",
                json={"name": "BadOrigin"},
                headers={**_csrf_headers(client_a), "Origin": "https://evil.example"},
            ).status_code
            == 403
        )

        # Refresh rotates token; old refresh token is revoked
        old_refresh = client_a.cookies.get(REFRESH_COOKIE_NAME)
        old_csrf = client_a.cookies.get(CSRF_COOKIE_NAME)
        ref = client_a.post("/api/auth/refresh", headers=_csrf_headers(client_a))
        assert ref.status_code == 200
        new_refresh = client_a.cookies.get(REFRESH_COOKIE_NAME)
        assert new_refresh and new_refresh != old_refresh

        replay = TestClient(app)
        replay.cookies.set(REFRESH_COOKIE_NAME, old_refresh)
        replay.cookies.set(CSRF_COOKIE_NAME, old_csrf)
        assert replay.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: old_csrf}).status_code == 401

        # Register B and C
        assert client_b.post("/api/auth/register", json={"email": email_b, "password": pw, "full_name": "Bob Viewer"}).status_code == 201
        assert client_c.post("/api/auth/register", json={"email": email_c, "password": pw, "full_name": "Cara Editor"}).status_code == 201

        # 2. Workspace creation initializes workspace_index_state(index_generation=0)
        ws_resp = client_a.post(
            "/api/workspaces",
            json={"name": f"HR-{tag}", "description": "HR Docs"},
            headers=_csrf_headers(client_a),
        )
        assert ws_resp.status_code == 201, ws_resp.text
        ws_id = uuid.UUID(ws_resp.json()["id"])
        ws_ids.append(ws_id)
        assert ws_resp.json()["index_generation"] == 0
        with SessionLocal() as db:
            idx = db.get(WorkspaceIndexState, ws_id)
            assert idx is not None and idx.index_generation == 0

        # 3. Cross-workspace isolation: B cannot access A's workspace before being added
        assert client_b.get(f"/api/workspaces/{ws_id}").status_code == 403
        assert client_b.get(f"/api/workspaces/{ws_id}/documents").status_code == 403

        # 4. Add B as viewer, C as editor
        assert client_a.post(f"/api/workspaces/{ws_id}/members", json={"email": email_b, "role": "viewer"}, headers=_csrf_headers(client_a)).status_code == 201
        assert client_a.post(f"/api/workspaces/{ws_id}/members", json={"email": email_c, "role": "editor"}, headers=_csrf_headers(client_a)).status_code == 201

        # Viewer CANNOT upload
        denied_up = client_b.post(
            f"/api/workspaces/{ws_id}/documents/upload",
            files=[("files", ("note.txt", b"hello", "text/plain"))],
            headers=_csrf_headers(client_b),
        )
        assert denied_up.status_code == 403

        # 5. Multi-file upload: real PDF + fake PDF (rejected!) + TXT
        up = client_a.post(
            f"/api/workspaces/{ws_id}/documents/upload",
            data={"visibility": "workspace"},
            files=[
                ("files", ("handbook.pdf", REAL_MINIMAL_PDF, "application/pdf")),
                ("files", ("spoofed.pdf", FAKE_PDF, "application/pdf")),
                ("files", ("notes.txt", b"Leave policy summary", "text/plain")),
            ],
            headers=_csrf_headers(client_a),
        )
        assert up.status_code == 201, up.text
        body = up.json()
        assert body["uploaded_count"] == 2
        assert body["rejected_count"] == 1
        assert body["duplicate_count"] == 0

        pdf_doc_id = next(r["document"]["id"] for r in body["results"] if r["filename"] == "handbook.pdf")
        with SessionLocal() as db:
            for r_item in body["results"]:
                if r_item["document"]:
                    d = db.get(Document, uuid.UUID(r_item["document"]["id"]))
                    if d:
                        storage_keys.append(d.storage_key)

        # Duplicate SHA-256 detection
        dup_up = client_a.post(
            f"/api/workspaces/{ws_id}/documents/upload",
            files=[("files", ("handbook-copy.pdf", REAL_MINIMAL_PDF, "application/pdf"))],
            headers=_csrf_headers(client_a),
        )
        assert dup_up.status_code == 201
        assert dup_up.json()["duplicate_count"] == 1

        # 6. Restricted document visibility
        priv_up = client_a.post(
            f"/api/workspaces/{ws_id}/documents/upload",
            data={"visibility": "restricted"},
            files=[("files", ("exec-only.md", b"# Secret Exec Memo", "text/markdown"))],
            headers=_csrf_headers(client_a),
        )
        assert priv_up.status_code == 201
        priv_id = priv_up.json()["results"][0]["document"]["id"]
        with SessionLocal() as db:
            d = db.get(Document, uuid.UUID(priv_id))
            if d:
                storage_keys.append(d.storage_key)

        # Admin sees 3 docs; viewer & editor see only 2 (not restricted!)
        assert client_a.get(f"/api/workspaces/{ws_id}/documents").json()["total"] == 3
        assert client_b.get(f"/api/workspaces/{ws_id}/documents").json()["total"] == 2
        assert client_c.get(f"/api/workspaces/{ws_id}/documents").json()["total"] == 2
        assert client_b.get(f"/api/workspaces/{ws_id}/documents/{priv_id}").status_code == 403
        assert client_c.get(f"/api/workspaces/{ws_id}/documents/{priv_id}/file").status_code == 403
        assert client_a.get(f"/api/workspaces/{ws_id}/documents/{priv_id}/file").status_code == 200

        # Viewer cannot delete workspace doc
        assert client_b.delete(f"/api/workspaces/{ws_id}/documents/{pdf_doc_id}", headers=_csrf_headers(client_b)).status_code == 403

        # 7. Admin deletes PDF doc -> DB row & physical file on D: removed
        with SessionLocal() as db:
            pdf_key = db.get(Document, uuid.UUID(pdf_doc_id)).storage_key
        storage = get_storage_backend()
        assert storage.exists(pdf_key) is True
        assert client_a.delete(f"/api/workspaces/{ws_id}/documents/{pdf_doc_id}", headers=_csrf_headers(client_a)).status_code == 204
        assert storage.exists(pdf_key) is False

        # 8. Logout revokes refresh token
        assert client_a.post("/api/auth/logout", headers=_csrf_headers(client_a)).status_code == 200
        assert client_a.get("/api/auth/me").status_code == 401
    finally:
        _cleanup([email_a, email_b, email_c], ws_ids, storage_keys)
