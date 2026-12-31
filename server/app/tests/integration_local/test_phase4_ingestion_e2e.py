"""Real Phase 4 End-to-End Ingestion Integration Tests — NO MOCKS.

Verifies against live PostgreSQL 16, Qdrant v1.21.0, Memurai 4.1.2,
Ollama nomic-embed-text, local RapidOCR, and D:\\rag\\storage\\documents:
1. Digital multi-page PDF -> no unnecessary OCR, page numbers preserved, PG+Qdrant+BM25 generation consistent
2. Scanned image-only PDF -> local RapidOCR runs automatically (ocr_used=True), text extracted & indexed
3. Idempotent re-index -> bumps index_generation, zero duplicate Qdrant points
4. Deletion -> purges PG rows, Qdrant points, physical file on D:, bumps index_generation, zero orphans
"""
from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.redis_client import get_cached_workspace_generation
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import check_workspace_index_consistency, run_ingestion_pipeline
from app.models.document import Document, DocumentChunk
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceIndexState
from app.repositories.auth_repo import create_user
from app.repositories.document_repo import create_document_record
from app.repositories.workspace_repo import create_workspace_with_owner
from app.services.document_service import delete_document_and_files

pytestmark = pytest.mark.integration


def _make_digital_2page_pdf() -> bytes:
    """Build a valid 2-page digital PDF with wrapped text fitting inside 612x792."""
    content1 = (
        b"BT /F1 12 Tf 50 720 Td (Page One: Reimbursement Policy) Tj "
        b"0 -22 Td (Employee travel meal reimbursement cap is 75 USD per day) Tj "
        b"0 -18 Td (with itemized receipts submitted within 14 business days.) Tj ET"
    )
    content2 = (
        b"BT /F1 12 Tf 50 720 Td (Page Two: Leave Policy 2026) Tj "
        b"0 -22 Td (Annual paid leave entitlement increased from 18 days in 2025) Tj "
        b"0 -18 Td (to 20 days per year in 2026 for all full-time staff.) Tj ET"
    )
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >> endobj\n",
        f"5 0 obj << /Length {len(content1)} >> stream\n".encode() + content1 + b"\nendstream endobj\n",
        f"6 0 obj << /Length {len(content2)} >> stream\n".encode() + content2 + b"\nendstream endobj\n",
        b"7 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return bytes(out)


def _make_scanned_pdf() -> bytes:
    """Render high-contrast text to an image and save as image-only PDF (zero text layer)."""
    img = Image.new("RGB", (1400, 420), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40)
    except Exception:
        font = ImageFont.load_default()
    draw.text((60, 80), "SCANNED POLICY MEMORANDUM 2026", fill="black", font=font)
    draw.text((60, 170), "Parental leave provides 16 weeks fully paid.", fill="black", font=font)
    draw.text((60, 260), "Approval code: HR-MEMO-9042", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()


def _store_doc_in_db(db, ws_id: uuid.UUID, owner_id: uuid.UUID, filename: str, data: bytes) -> Document:
    storage = get_storage_backend()
    doc_id = uuid.uuid4()
    key = build_storage_key(str(ws_id), str(doc_id), 1, ".pdf")
    size = storage.save_bytes(key, data, content_type="application/pdf")
    doc = create_document_record(
        db,
        doc_id=doc_id,
        workspace_id=ws_id,
        owner_id=owner_id,
        filename=filename,
        storage_key=key,
        mime_type="application/pdf",
        file_size=size,
        sha256=compute_sha256(data),
        visibility="workspace",
    )
    db.commit()
    db.refresh(doc)
    return doc


def test_real_digital_and_scanned_pdf_ingestion_consistency_and_delete():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    remaining_keys: list[str] = []

    try:
        with SessionLocal() as db:
            user = create_user(db, f"ingest-{tag}@example.com", "unused-hash", "Ingest Tester")
            ws, _m, _idx = create_workspace_with_owner(db, f"IngestWS-{tag}", None, user.id)
            db.commit()
            user_id = user.id
            ws_id = ws.id
            assert db.get(WorkspaceIndexState, ws_id).index_generation == 0

            digital_doc = _store_doc_in_db(db, ws_id, user_id, "digital-2p.pdf", _make_digital_2page_pdf())
            scanned_doc = _store_doc_in_db(db, ws_id, user_id, "scanned-memo.pdf", _make_scanned_pdf())
            digital_id, scanned_id = digital_doc.id, scanned_doc.id
            remaining_keys.extend([digital_doc.storage_key, scanned_doc.storage_key])

        # 1. Ingest digital 2-page PDF (OCR must NOT run unnecessarily)
        res1 = run_ingestion_pipeline(digital_id)
        assert res1["status"] == "INDEXED"
        assert res1["ocr_used"] is False
        assert res1["page_count"] == 2
        assert res1["index_generation"] == 1
        assert get_cached_workspace_generation(str(ws_id)) == 1

        with SessionLocal() as db:
            chunks = db.execute(
                select(DocumentChunk).where(DocumentChunk.document_id == digital_id)
            ).scalars().all()
            pages = {c.page_number for c in chunks}
            assert 1 in pages and 2 in pages
            assert all(c.embedding_dim == 768 for c in chunks)
            assert any("reimbursement" in c.bm25_tokens for c in chunks)

        # 2. Ingest scanned image-only PDF (local RapidOCR MUST run)
        res2 = run_ingestion_pipeline(scanned_id)
        assert res2["status"] == "INDEXED"
        assert res2["ocr_used"] is True
        assert res2["index_generation"] == 2
        assert get_cached_workspace_generation(str(ws_id)) == 2

        with SessionLocal() as db:
            scanned_chunks = db.execute(
                select(DocumentChunk).where(DocumentChunk.document_id == scanned_id)
            ).scalars().all()
            combined = " ".join(c.extracted_text for c in scanned_chunks).lower()
            assert "parental" in combined or "9042" in combined or "leave" in combined, f"Unexpected OCR text: {combined}"

            cons = check_workspace_index_consistency(db, ws_id)
            assert cons["consistent"] is True
            assert cons["postgres_chunk_count"] == cons["qdrant_point_count"]

        # 3. Idempotent re-index on digital PDF (no duplicates, gen bumps to 3)
        res3 = run_ingestion_pipeline(digital_id)
        assert res3["index_generation"] == 3
        with SessionLocal() as db:
            cons = check_workspace_index_consistency(db, ws_id)
            assert cons["consistent"] is True

        # 4. Delete both documents -> zero Qdrant orphans, index_generation bumps to 5, files gone from D:
        with SessionLocal() as db:
            d1 = db.get(Document, digital_id)
            k1 = d1.storage_key
            delete_document_and_files(db, doc=d1, user_id=user_id)
            assert storage.exists(k1) is False

            d2 = db.get(Document, scanned_id)
            k2 = d2.storage_key
            delete_document_and_files(db, doc=d2, user_id=user_id)
            assert storage.exists(k2) is False

            cons_after = check_workspace_index_consistency(db, ws_id)
            assert cons_after["consistent"] is True
            assert cons_after["postgres_chunk_count"] == 0
            assert cons_after["qdrant_point_count"] == 0
            assert db.get(WorkspaceIndexState, ws_id).index_generation == 5
            remaining_keys.clear()
    finally:
        for k in remaining_keys:
            storage.delete(k)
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
