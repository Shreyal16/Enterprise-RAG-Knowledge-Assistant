"""Comprehensive Phase 4 Fixture, Cross-Service Consistency & Security Tests (NO MOCKS except targeted fault injection)."""
from __future__ import annotations

import io
import uuid
from unittest.mock import patch

import docx
import pytest
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches
from pypdf import PdfReader, PdfWriter
from qdrant_client.models import FieldCondition, Filter, MatchValue, PointStruct
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.redis_client import get_cached_workspace_generation, get_redis_client
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import (
    check_workspace_index_consistency,
    reconcile_workspace_orphans,
    run_ingestion_pipeline,
)
from app.models.document import Document, DocumentChunk
from app.models.evaluation import AuditEvent
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.auth_repo import create_user
from app.repositories.document_repo import create_document_record
from app.repositories.index_state_repo import get_workspace_index_generation
from app.repositories.workspace_repo import create_workspace_with_owner
from app.services.document_service import delete_document_and_files

pytestmark = pytest.mark.integration


def _pdf_from_streams(page_streams: list[bytes]) -> bytes:
    n = len(page_streams)
    # obj 1: Catalog, obj 2: Pages, obj 3: Font, then (Page, Content) pairs
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {n} >> endobj\n".encode(),
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    for i, stream in enumerate(page_streams):
        page_num = 4 + 2 * i
        cnt_num = page_num + 1
        objs.append(
            f"{page_num} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cnt_num} 0 R >> endobj\n".encode()
        )
        objs.append(
            f"{cnt_num} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(out)


def _make_multicolumn_pdf() -> bytes:
    s = (
        b"BT /F1 11 Tf "
        b"40 720 Td (LEFT COLUMN HEADER) Tj 0 -18 Td (Alpha reimbursement rule 101.) Tj "
        b"0 -16 Td (Meals capped at 75 USD daily.) Tj ET "
        b"BT /F1 11 Tf "
        b"320 720 Td (RIGHT COLUMN HEADER) Tj 0 -18 Td (Beta travel approval rule 202.) Tj "
        b"0 -16 Td (Flights require manager signoff.) Tj ET"
    )
    return _pdf_from_streams([s])


def _make_table_pdf() -> bytes:
    s = (
        b"BT /F1 11 Tf 50 720 Td (Annual Leave Summary Table) Tj "
        b"0 -26 Td (Year      | Days | Carryover) Tj "
        b"0 -16 Td (2024      | 15   | 5 days) Tj "
        b"0 -16 Td (2025      | 18   | 7 days) Tj "
        b"0 -16 Td (2026      | 20   | 10 days) Tj ET"
    )
    return _pdf_from_streams([s])


def _make_mixed_scanned_digital_pdf() -> bytes:
    digital_bytes = _pdf_from_streams([
        b"BT /F1 12 Tf 50 720 Td (Digital Page One: Remote work stipend is 1200 USD every 36 months.) Tj ET"
    ])
    img = Image.new("RGB", (1400, 320), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40)
    except Exception:
        font = ImageFont.load_default()
    draw.text((60, 120), "SCANNED PAGE TWO: Code ZETA-7781 approved.", fill="black", font=font)
    sbuf = io.BytesIO()
    img.save(sbuf, format="PDF", resolution=150.0)
    sbuf.seek(0)

    writer = PdfWriter()
    writer.add_page(PdfReader(io.BytesIO(digital_bytes)).pages[0])
    writer.add_page(PdfReader(sbuf).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _make_larger_8page_pdf() -> bytes:
    streams = [
        (
            f"BT /F1 12 Tf 50 720 Td (Chapter {i}: Enterprise Policy Section {i}00) Tj "
            f"0 -20 Td (Unique control identifier CTRL-{i}90{i} applies strictly to page {i}.) Tj "
            f"0 -18 Td (Annual audit verification occurs during quarter {(i % 4) + 1} each year.) Tj ET"
        ).encode()
        for i in range(1, 9)
    ]
    return _pdf_from_streams(streams)


def _make_docx() -> bytes:
    d = docx.Document()
    d.add_heading("Security Policy DOCX", level=1)
    d.add_paragraph("Hardware MFA tokens are mandatory for all production access.")
    t = d.add_table(rows=3, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Severity", "SLA"
    t.cell(1, 0).text, t.cell(1, 1).text = "SEV-1", "15 minutes"
    t.cell(2, 0).text, t.cell(2, 1).text = "SEV-2", "2 hours"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_pptx() -> bytes:
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Q4 Architecture Review"
    s1.placeholders[1].text = "Local inference uses Qwen3 4B Q3_K_M on RTX 3050."
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Storage Policy"
    s2.placeholders[1].text = "All persistent indexes and models remain on D drive."
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _create_doc(db, ws_id, owner_id, filename, data, mime, visibility="workspace") -> Document:
    storage = get_storage_backend()
    doc_id = uuid.uuid4()
    ext = "." + filename.rsplit(".", 1)[1].lower()
    key = build_storage_key(str(ws_id), str(doc_id), 1, ext)
    size = storage.save_bytes(key, data, content_type=mime)
    doc = create_document_record(
        db,
        doc_id=doc_id,
        workspace_id=ws_id,
        owner_id=owner_id,
        filename=filename,
        storage_key=key,
        mime_type=mime,
        file_size=size,
        sha256=compute_sha256(data),
        visibility=visibility,
    )
    db.commit()
    db.refresh(doc)
    return doc


def test_multiformat_fixtures_consistency_memurai_recovery_and_security():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id = owner_id = other_id = None
    keys_to_clean: list[str] = []

    try:
        with SessionLocal() as db:
            owner = create_user(db, f"p4-owner-{tag}@example.com", "unused", "Owner")
            other = create_user(db, f"p4-other-{tag}@example.com", "unused", "Other")
            ws, _m, _idx = create_workspace_with_owner(db, f"P4Fixtures-{tag}", None, owner.id)
            db.commit()
            owner_id, other_id, ws_id = owner.id, other.id, ws.id

            docs = {
                "multi": _create_doc(db, ws_id, owner_id, "multi-col.pdf", _make_multicolumn_pdf(), "application/pdf"),
                "table": _create_doc(db, ws_id, owner_id, "table-heavy.pdf", _make_table_pdf(), "application/pdf"),
                "mixed": _create_doc(db, ws_id, owner_id, "mixed.pdf", _make_mixed_scanned_digital_pdf(), "application/pdf"),
                "large": _create_doc(db, ws_id, owner_id, "large-8p.pdf", _make_larger_8page_pdf(), "application/pdf"),
                "docx": _create_doc(db, ws_id, owner_id, "security.docx", _make_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                "pptx": _create_doc(db, ws_id, owner_id, "arch.pptx", _make_pptx(), "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
                "txt": _create_doc(db, ws_id, owner_id, "notes.txt", b"Expense approval requires VP signoff over 10000 USD.", "text/plain"),
                "md": _create_doc(db, ws_id, owner_id, "policy.md", b"# Leave Matrix\n\n| Year | Days |\n|---|---|\n| 2026 | 20 |\n", "text/markdown"),
                "restricted": _create_doc(db, ws_id, owner_id, "secret.md", b"# Executive Secret\n\nAcquisition target Project Orion.", "text/markdown", visibility="restricted"),
                "malformed": _create_doc(db, ws_id, owner_id, "corrupt.pdf", b"%PDF-1.4\n<<<NOT VALID PDF OBJECTS>>>", "application/pdf"),
            }
            doc_ids = {k: v.id for k, v in docs.items()}
            keys_to_clean = [v.storage_key for v in docs.values()]

        # 1. Ingest all valid fixtures
        for label in ("multi", "table", "mixed", "large", "docx", "pptx", "txt", "md", "restricted"):
            res = run_ingestion_pipeline(doc_ids[label])
            assert res["status"] == "INDEXED", f"{label} failed: {res}"

        # Assertions per fixture
        with SessionLocal() as db:
            multi_txt = " ".join(c.extracted_text for c in db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["multi"])).scalars())
            assert "101" in multi_txt and "202" in multi_txt

            table_txt = " ".join(c.extracted_text for c in db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["table"])).scalars())
            assert "2024" in table_txt and "2026" in table_txt and "10 days" in table_txt

            mixed_doc = db.get(Document, doc_ids["mixed"])
            assert mixed_doc.page_count == 2
            mixed_chunks = db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["mixed"])).scalars().all()
            mixed_pages = {c.page_number for c in mixed_chunks}
            assert 1 in mixed_pages and 2 in mixed_pages
            mixed_txt = " ".join(c.extracted_text for c in mixed_chunks)
            assert "1200" in mixed_txt
            assert "ZETA" in mixed_txt.upper() or "7781" in mixed_txt, f"Missing OCR from page 2: {mixed_txt}"

            large_chunks = db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["large"])).scalars().all()
            assert {c.page_number for c in large_chunks} == set(range(1, 9))
            hashes = [c.content_hash for c in large_chunks]
            assert len(hashes) == len(set(hashes)), "Duplicate chunk content detected!"

            docx_txt = " ".join(c.extracted_text for c in db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["docx"])).scalars())
            assert "MFA" in docx_txt and "SEV-1" in docx_txt

            pptx_txt = " ".join(c.extracted_text for c in db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["pptx"])).scalars())
            assert "Qwen3" in pptx_txt and "D drive" in pptx_txt

            md_chunks = db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["md"])).scalars().all()
            assert any(c.chunk_type == "table" for c in md_chunks)

        # 2. Malformed PDF fails gracefully (NEVER marked INDEXED, 0 chunks)
        with pytest.raises(Exception):
            run_ingestion_pipeline(doc_ids["malformed"])
        with SessionLocal() as db:
            bad = db.get(Document, doc_ids["malformed"])
            assert bad.status == "FAILED"
            assert bad.error_message
            assert db.execute(select(DocumentChunk).where(DocumentChunk.document_id == doc_ids["malformed"])).scalars().all() == []

        # 3. Security: Qdrant payloads contain workspace_id, visibility, owner_id & enforce restricted filter
        qdrant = QdrantStore()
        auth_filter_other = Filter(
            must=[FieldCondition(key="workspace_id", match=MatchValue(value=str(ws_id)))],
            should=[
                FieldCondition(key="visibility", match=MatchValue(value="workspace")),
                FieldCondition(key="owner_id", match=MatchValue(value=str(other_id))),
            ],
        )
        other_hits = qdrant.client.scroll(
            collection_name=qdrant.collection,
            scroll_filter=auth_filter_other,
            limit=100,
            with_payload=True,
        )[0]
        assert all(p.payload.get("visibility") == "workspace" for p in other_hits)
        assert not any("secret.md" == p.payload.get("document_name") for p in other_hits)
        for p in other_hits:
            assert p.payload["workspace_id"] == str(ws_id)
            assert p.payload["owner_id"] == str(owner_id)
            assert p.payload["visibility"] in {"workspace", "restricted"}

        auth_filter_owner = Filter(
            must=[
                FieldCondition(key="workspace_id", match=MatchValue(value=str(ws_id))),
                FieldCondition(key="document_id", match=MatchValue(value=str(doc_ids["restricted"]))),
                FieldCondition(key="owner_id", match=MatchValue(value=str(owner_id))),
            ]
        )
        owner_hits = qdrant.client.scroll(
            collection_name=qdrant.collection,
            scroll_filter=auth_filter_owner,
            limit=10,
            with_payload=True,
        )[0]
        assert len(owner_hits) >= 1 and owner_hits[0].payload["visibility"] == "restricted"

        # 4. Coordinated cleanup fault injection + orphan reconciliation
        with SessionLocal() as db:
            txt_doc = db.get(Document, doc_ids["txt"])
            with patch.object(QdrantStore, "delete_document_points", side_effect=RuntimeError("simulated qdrant outage")):
                delete_document_and_files(db, doc=txt_doc, user_id=owner_id)
            # Durable cleanup_pending event recorded!
            pending_ev = db.execute(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == ws_id,
                    AuditEvent.event_type == "document.cleanup_pending",
                )
            ).scalars().all()
            assert len(pending_ev) >= 1

            # Consistency check detects the Qdrant orphan
            before = check_workspace_index_consistency(db, ws_id)
            assert before["consistent"] is False
            assert before["orphan_in_qdrant_count"] >= 1

            # Idempotent orphan reconciliation repairs it completely
            rec = reconcile_workspace_orphans(db, ws_id, actor_user_id=owner_id)
            assert rec["removed_qdrant_orphans"] >= 1
            assert rec["consistency_after"]["consistent"] is True

        # 5. Memurai key loss / unavailability recovery via PostgreSQL authority
        r = get_redis_client()
        r.delete(f"bm25:gen:{ws_id}")
        assert get_cached_workspace_generation(str(ws_id)) is None
        with SessionLocal() as db:
            pg_gen = get_workspace_index_generation(db, ws_id)
            assert pg_gen >= 10  # 9 ingests + 1 delete
    finally:
        qdrant = QdrantStore()
        if ws_id:
            with SessionLocal() as db:
                for d in db.execute(select(Document).where(Document.workspace_id == ws_id)).scalars().all():
                    qdrant.delete_document_points(ws_id, d.id)
                ws = db.get(Workspace, ws_id)
                if ws:
                    db.delete(ws)
                for uid in (owner_id, other_id):
                    if uid:
                        u = db.get(User, uid)
                        if u:
                            db.delete(u)
                db.commit()
            # Clean any leftover orphan points from test workspace
            leftovers = list(qdrant.list_workspace_point_ids(ws_id))
            if leftovers:
                qdrant.delete_point_ids(leftovers)
        for k in keys_to_clean:
            storage.delete(k)
