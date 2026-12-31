from __future__ import annotations

import uuid

from app.ingestion.chunker import ParsedBlock, build_structure_aware_chunks, tokenize_for_bm25


def test_tokenize_for_bm25_preserves_ids_and_dates():
    tokens = tokenize_for_bm25("SEV-1 incident policy for Q3_K_M models in 2026 requires 15m ACK.")
    assert "sev-1" in tokens
    assert "q3_k_m" in tokens
    assert "2026" in tokens
    assert "15m" in tokens
    assert "the" not in tokens


def test_structure_aware_chunking_preserves_headings_tables_and_idempotency():
    doc_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    blocks = [
        ParsedBlock(
            text="Employees accrue 20 days of annual paid leave in 2026.",
            page_number=1,
            section_heading="Leave Policy",
            block_type="text",
        ),
        ParsedBlock(
            text="| Year | Days |\n|---|---|\n| 2024 | 15 |\n| 2025 | 18 |\n| 2026 | 20 |",
            page_number=2,
            section_heading="Leave Policy Table",
            block_type="table",
        ),
    ]
    first = build_structure_aware_chunks(
        blocks,
        document_id=doc_id,
        workspace_id=ws_id,
        document_name="handbook.pdf",
        document_version=1,
        chunk_size_tokens=200,
        chunk_overlap_tokens=30,
    )
    second = build_structure_aware_chunks(
        blocks,
        document_id=doc_id,
        workspace_id=ws_id,
        document_name="handbook.pdf",
        document_version=1,
        chunk_size_tokens=200,
        chunk_overlap_tokens=30,
    )
    assert len(first) == 2
    assert first[0].page_number == 1
    assert first[0].section_heading == "Leave Policy"
    assert first[1].chunk_type == "table"
    assert first[1].page_number == 2
    assert "2026 | 20" in first[1].extracted_text
    # Deterministic idempotent chunk IDs across retries
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert [c.content_hash for c in first] == [c.content_hash for c in second]
