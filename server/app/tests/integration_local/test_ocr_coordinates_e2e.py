"""Real E2E tests for OCR-coordinate-based citation highlighting (100% local/offline).

Covers ALL 5 required fixtures against live PostgreSQL 16, Qdrant, Memurai,
RapidOCR, nomic-embed-text, and citation validation:
1. Scanned PDF with single-line citation
2. Scanned PDF with multi-line citation
3. Mixed digital + scanned PDF (per-page strategy)
4. Rotated scanned PDF (/Rotate 90)
5. Multi-page scanned PDF with citations on different pages + original PDF unmodified check
"""
from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from app.core.database import SessionLocal
from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import run_ingestion_pipeline
from app.models.document import DocumentChunk
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.citations.validator import validate_and_build_citations
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval
from app.rag.retrieval.qdrant_store import QdrantStore
from app.repositories.auth_repo import create_user
from app.repositories.document_repo import create_document_record
from app.repositories.workspace_repo import create_workspace_with_owner
from sqlalchemy import select

pytestmark = pytest.mark.integration


def _load_font(size: int = 28):
    for candidate in (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\cour.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def _make_scanned_page_pdf(lines: list[str], *, width: int = 1200, height: int = 800, y_start: int = 120, rotate: int = 0) -> bytes:
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    font = _load_font(30)
    y = y_start
    for ln in lines:
        draw.text((80, y), ln, fill="black", font=font)
        y += 58
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150.0)
    if rotate == 0:
        return buf.getvalue()
    reader = PdfReader(io.BytesIO(buf.getvalue()))
    writer = PdfWriter()
    page = reader.pages[0]
    page.rotate(rotate)
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _make_digital_page_pdf(lines: list[str]) -> bytes:
    esc = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
    cmds = ["BT", "/F1 12 Tf", "50 720 Td", "18 TL"]
    for i, ln in enumerate(esc):
        cmds.append(f"({ln}) Tj" if i == 0 else f"T* ({ln}) Tj")
    cmds.append("ET")
    stream = "\n".join(cmds).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>".encode(),
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for i, o in enumerate(objs, 1):
        offs.append(len(buf))
        buf.extend(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
    xr = len(buf)
    buf.extend(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode())
    for o in offs[1:]:
        buf.extend(f"{o:010d} 00000 n \n".encode())
    buf.extend(f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xr}\n%%EOF\n".encode())
    return bytes(buf)


def _merge_pdfs(pdf_list: list[bytes]) -> bytes:
    writer = PdfWriter()
    for raw in pdf_list:
        reader = PdfReader(io.BytesIO(raw))
        for page in reader.pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _ingest_pdf(ws_id: uuid.UUID, owner_id: uuid.UUID, filename: str, data: bytes) -> tuple[uuid.UUID, str]:
    storage = get_storage_backend()
    doc_id = uuid.uuid4()
    key = build_storage_key(str(ws_id), str(doc_id), 1, ".pdf")
    storage.save_bytes(key, data, content_type="application/pdf")
    with SessionLocal() as db:
        create_document_record(
            db,
            doc_id=doc_id,
            workspace_id=ws_id,
            owner_id=owner_id,
            filename=filename,
            storage_key=key,
            mime_type="application/pdf",
            file_size=len(data),
            sha256=compute_sha256(data),
            visibility="workspace",
        )
        db.commit()
    res = run_ingestion_pipeline(doc_id)
    assert res["status"] == "INDEXED"
    return doc_id, key


def test_ocr_coordinates_all_5_fixtures():
    storage = get_storage_backend()
    tag = uuid.uuid4().hex[:8]
    ws_id = owner_id = None
    keys: list[str] = []

    try:
        with SessionLocal() as db:
            owner = create_user(db, f"ocr-e2e-{tag}@example.com", "unused", "OCR E2E")
            ws, _m, _idx = create_workspace_with_owner(db, f"OCRE2E-{tag}", None, owner.id)
            db.commit()
            owner_id, ws_id = owner.id, ws.id

        # 1. Single-line scanned PDF
        f1_bytes = _make_scanned_page_pdf(["Emergency backup generator test code is ALPHA-7721."])
        f1_id, f1_key = _ingest_pdf(ws_id, owner_id, "single_line_scan.pdf", f1_bytes)
        keys.append(f1_key)

        # 2. Multi-line scanned PDF
        f2_bytes = _make_scanned_page_pdf([
            "Enterprise Data Retention Policy 2026",
            "Customer invoices must be archived for seven years.",
            "Encrypted backups are replicated daily to secondary storage.",
            "Temporary staging exports expire automatically after thirty days.",
        ], y_start=320)
        f2_id, f2_key = _ingest_pdf(ws_id, owner_id, "multi_line_scan.pdf", f2_bytes)
        keys.append(f2_key)

        # 3. Mixed digital (p.1) + scanned (p.2) PDF
        f3_p1 = _make_digital_page_pdf([
            "Digital Section One Overview",
            "The standard office security badge fee is $25 for replacement.",
        ])
        f3_p2 = _make_scanned_page_pdf([
            "Scanned Addendum Page Two",
            "Warehouse forklift inspection happens every Tuesday morning.",
        ])
        f3_bytes = _merge_pdfs([f3_p1, f3_p2])
        f3_id, f3_key = _ingest_pdf(ws_id, owner_id, "mixed_digital_scanned.pdf", f3_bytes)
        keys.append(f3_key)

        # 4. Rotated scanned PDF (/Rotate 90 CW)
        f4_bytes = _make_scanned_page_pdf([
            "Rotated Maintenance Order",
            "Cooling tower valve pressure limit is 140 PSI.",
        ], width=1200, height=700, rotate=90)
        f4_id, f4_key = _ingest_pdf(ws_id, owner_id, "rotated_90_scan.pdf", f4_bytes)
        keys.append(f4_key)

        # 5. Multi-page scanned PDF (Page 1 & Page 2 distinct facts)
        f5_p1 = _make_scanned_page_pdf(["Page One Travel Policy: hotel cap is $220 per night."])
        f5_p2 = _make_scanned_page_pdf(["Page Two Equipment Budget: laptop allowance is $1800 per hire."])
        f5_bytes = _merge_pdfs([f5_p1, f5_p2])
        orig_sha = hashlib.sha256(f5_bytes).hexdigest()
        f5_id, f5_key = _ingest_pdf(ws_id, owner_id, "multi_page_scan.pdf", f5_bytes)
        keys.append(f5_key)

        # Verify Qdrant payloads carry has_ocr_regions flags
        qdrant = QdrantStore()
        with SessionLocal() as db:
            # Verify Fixture 1 (single-line) in PG + Qdrant + Retrieval + CitationValidator
            f1_chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == f1_id)).all()
            assert len(f1_chunks) == 1
            assert f1_chunks[0].ocr_meta_json is not None
            assert len(f1_chunks[0].ocr_meta_json["regions"]) >= 1
            q_pts = qdrant.client.retrieve(
                collection_name=qdrant.collection,
                ids=[str(f1_chunks[0].chunk_id)],
                with_payload=True,
            )
            assert q_pts[0].payload["has_ocr_regions"] is True

            r1 = run_hybrid_retrieval(
                db,
                query="What is the emergency backup generator test code?",
                workspace_id=ws_id,
                user_id=owner_id,
                role="admin",
                config=RetrievalConfig(document_ids=[f1_id], rerank_enabled=False),
            )
            c1 = validate_and_build_citations(
                "The emergency backup generator test code is ALPHA-7721 [C1].",
                r1.selected_context,
                query="What is the emergency backup generator test code?",
            )
            assert c1.citations[0]["highlight_strategy"] == "ocr_bbox"
            hl1 = c1.citations[0]["ocr_highlight"]
            assert hl1["available"] is True
            assert hl1["page_rotation"] == 0
            assert len(hl1["regions"]) >= 1
            assert hl1["regions"][0]["confidence"] > 0.5
            assert len(hl1["regions"][0]["polygon"]) == 4

            # Verify Fixture 2 (multi-line scanned PDF)
            r2 = run_hybrid_retrieval(
                db,
                query="How long are customer invoices archived and how are backups replicated?",
                workspace_id=ws_id,
                user_id=owner_id,
                role="admin",
                config=RetrievalConfig(document_ids=[f2_id], rerank_enabled=False),
            )
            c2 = validate_and_build_citations(
                "Customer invoices must be archived for seven years and encrypted backups are replicated daily [C1].",
                r2.selected_context,
                query="How long are customer invoices archived and how are backups replicated?",
            )
            hl2 = c2.citations[0]["ocr_highlight"]
            assert hl2["available"] is True
            assert len(hl2["regions"]) >= 2, f"Expected multi-line regions, got {hl2['regions']}"

            # Verify Fixture 3 (mixed digital p.1 vs scanned p.2)
            f3_chunks = sorted(
                db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == f3_id)).all(),
                key=lambda ch: ch.page_number or 0,
            )
            assert f3_chunks[0].page_number == 1 and f3_chunks[0].ocr_meta_json is None
            assert f3_chunks[1].page_number == 2 and f3_chunks[1].ocr_meta_json is not None

            # Verify Fixture 4 (rotated 90° scanned PDF)
            f4_chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == f4_id)).all()
            meta4 = f4_chunks[0].ocr_meta_json
            assert meta4 is not None
            assert meta4["page_rotation"] == 90
            # Post-rotation image is portrait (height > width) for rotated 1200x700 landscape scan
            assert meta4["image_height"] > meta4["image_width"]
            for reg in meta4["regions"]:
                x0, y0, x1, y1 = reg["bbox"]
                assert 0 <= x0 < x1 <= meta4["image_width"]
                assert 0 <= y0 < y1 <= meta4["image_height"]

            # Verify Fixture 5 (multiple citations on different pages + original PDF unmodified)
            r5 = run_hybrid_retrieval(
                db,
                query="hotel cap and laptop allowance",
                workspace_id=ws_id,
                user_id=owner_id,
                role="admin",
                config=RetrievalConfig(document_ids=[f5_id], rerank_enabled=False, final_context_count=2),
            )
            assert len(r5.selected_context) == 2
            c5 = validate_and_build_citations(
                "Hotel cap is $220 [C1] and laptop allowance is $1800 [C2].",
                r5.selected_context,
                query="What are the hotel cap and laptop allowance?",
            )
            assert len(c5.citations) == 2
            pages = {c["page_number"] for c in c5.citations}
            assert pages == {1, 2}
            for cit in c5.citations:
                assert cit["highlight_strategy"] == "ocr_bbox"
                assert cit["ocr_highlight"]["available"] is True
                assert cit["ocr_highlight"]["page_number"] == cit["page_number"]

            # Confirm original stored PDF bytes are untouched (SHA-256 identical)
            stored_sha = hashlib.sha256(storage.read_bytes(f5_key)).hexdigest()
            assert stored_sha == orig_sha

        print("\n=== OCR COORDINATE 5-FIXTURE E2E PASSED ===")
        print(f"F1 single-line: {len(hl1['regions'])} region(s), conf={hl1['regions'][0]['confidence']}")
        print(f"F2 multi-line:  {len(hl2['regions'])} region(s)")
        print(f"F3 mixed:       p.1 digital (ocr_meta=None), p.2 scanned ({len(f3_chunks[1].ocr_meta_json['regions'])} regions)")
        print(f"F4 rotated 90°: rot={meta4['page_rotation']}°, img={meta4['image_width']}x{meta4['image_height']}, {len(meta4['regions'])} regions")
        print(f"F5 multi-page:  pages={sorted(pages)}, orig_sha256_intact=True")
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
            if owner_id:
                u = db.get(User, owner_id)
                if u:
                    db.delete(u)
            db.commit()
        for k in keys:
            storage.delete(k)
