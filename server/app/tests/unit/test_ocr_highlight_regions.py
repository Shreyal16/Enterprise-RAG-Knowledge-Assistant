from __future__ import annotations

import uuid

from app.ingestion.chunker import ParsedBlock, build_structure_aware_chunks
from app.rag.citations.validator import validate_and_build_citations
from app.rag.retrieval.rrf import reciprocal_rank_fusion
from app.rag.retrieval.types import RetrievedCandidate


def _ocr_meta(page: int, regions: list[dict], *, rot: int = 0, w: int = 1200, h: int = 1600) -> dict:
    return {
        "source_type": "ocr",
        "engine": "rapidocr",
        "page_number": page,
        "image_width": w,
        "image_height": h,
        "render_scale": 2.0,
        "page_rotation": rot,
        "coord_space": "image_pixels_top_left",
        "regions": regions,
    }


def _cand(cid: str, doc: str, page: int, text: str, ocr_meta: dict | None = None) -> RetrievedCandidate:
    return RetrievedCandidate(
        chunk_id=cid,
        document_id=f"doc-{cid}",
        document_name=doc,
        page_number=page,
        page_end=page,
        section_heading=None,
        chunk_type="text",
        extracted_text=text,
        content_hash=f"hash-{cid}",
        visibility="workspace",
        owner_id="u-1",
        citation_id=cid,
        ocr_meta=ocr_meta,
    )


def test_chunker_preserves_ocr_meta_and_splits_digital_vs_ocr_boundaries():
    doc_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    meta = _ocr_meta(
        2,
        [
            {
                "text": "Scanned reimbursement cap is $85 daily.",
                "confidence": 0.97,
                "polygon": [[100, 200], [700, 200], [700, 230], [100, 230]],
                "bbox": [100, 200, 700, 230],
            }
        ],
    )
    blocks = [
        ParsedBlock(text="Digital intro paragraph on page 1.", page_number=1, ocr_meta=None),
        ParsedBlock(text="Scanned reimbursement cap is $85 daily.", page_number=2, ocr_meta=meta),
    ]
    chunks = build_structure_aware_chunks(
        blocks,
        document_id=doc_id,
        workspace_id=ws_id,
        document_name="mixed.pdf",
    )
    assert len(chunks) == 2
    assert chunks[0].ocr_meta is None
    assert chunks[1].ocr_meta is not None
    assert chunks[1].ocr_meta["page_number"] == 2
    assert len(chunks[1].ocr_meta["regions"]) == 1


def test_rrf_preserves_ocr_meta_from_dense_and_bm25():
    meta = _ocr_meta(1, [{"text": "Code ZQ-44", "confidence": 0.99, "polygon": [[1, 1], [2, 1], [2, 2], [1, 2]], "bbox": [1, 1, 2, 2]}])
    d_cand = _cand("c1", "scan.pdf", 1, "Code ZQ-44", ocr_meta=None)
    b_cand = _cand("c1", "scan.pdf", 1, "Code ZQ-44", ocr_meta=meta)
    fused = reciprocal_rank_fusion([d_cand], [b_cand])
    assert len(fused) == 1
    assert fused[0].ocr_meta is not None
    assert fused[0].ocr_meta["regions"][0]["text"] == "Code ZQ-44"


def test_validator_returns_ocr_regions_text_layer_and_unavailable_honestly():
    regions = [
        {"text": "Company Holiday Schedule 2026", "confidence": 0.99, "polygon": [[80, 100], [500, 100], [500, 130], [80, 130]], "bbox": [80, 100, 500, 130]},
        {"text": "Annual security audit completes in October", "confidence": 0.96, "polygon": [[80, 300], [680, 300], [680, 330], [80, 330]], "bbox": [80, 300, 680, 330]},
        {"text": "Audit findings must be remediated within 30 days", "confidence": 0.95, "polygon": [[80, 340], [720, 340], [720, 370], [80, 370]], "bbox": [80, 340, 720, 370]},
    ]
    c_ocr = _cand("C1", "scan.pdf", 1, " ".join(r["text"] for r in regions), ocr_meta=_ocr_meta(1, regions, rot=90))
    c_dig = _cand("C2", "digital.pdf", 3, "Digital policy text on page 3.", ocr_meta=None)
    c_nocoord = _cand("C3", "legacy.pdf", 1, "Legacy OCR text", ocr_meta={"source_type": "ocr", "engine": "tesseract", "regions": []})

    res = validate_and_build_citations(
        "The security audit finishes in October and must be remediated within 30 days [C1]. Digital note [C2]. Legacy note [C3].",
        [c_ocr, c_dig, c_nocoord],
        query="When does the security audit finish and what is the remediation window?",
    )
    by_id = {c["citation_id"]: c for c in res.citations}

    # Scanned multi-line citation
    assert by_id["C1"]["highlight_strategy"] == "ocr_bbox"
    hl1 = by_id["C1"]["ocr_highlight"]
    assert hl1["available"] is True
    assert hl1["page_rotation"] == 90
    assert len(hl1["regions"]) == 2
    assert "October" in hl1["regions"][0]["text"]
    assert "30 days" in hl1["regions"][1]["text"]

    # Digital citation preserves text_layer strategy
    assert by_id["C2"]["highlight_strategy"] == "text_layer"
    assert by_id["C2"]["ocr_highlight"] is None

    # OCR without coordinates reports unavailable honestly
    assert by_id["C3"]["highlight_strategy"] == "unavailable"
    assert by_id["C3"]["ocr_highlight"]["available"] is False
