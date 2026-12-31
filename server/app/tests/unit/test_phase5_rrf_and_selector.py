from __future__ import annotations

from app.rag.retrieval.context_selector import select_context_chunks
from app.rag.retrieval.query_understanding import analyze_query
from app.rag.retrieval.rrf import reciprocal_rank_fusion
from app.rag.retrieval.types import RetrievedCandidate


def _cand(cid: str, doc_id: str, text: str, chash: str, dense=None, bm25=None) -> RetrievedCandidate:
    return RetrievedCandidate(
        chunk_id=cid,
        document_id=doc_id,
        document_name=f"{doc_id}.pdf",
        page_number=1,
        page_end=1,
        section_heading=None,
        chunk_type="text",
        extracted_text=text,
        content_hash=chash,
        visibility="workspace",
        owner_id="owner-1",
        dense_score=dense,
        bm25_score=bm25,
    )


def test_rrf_deduplicates_and_boosts_consensus():
    a = _cand("c1", "d1", "leave policy", "h1", dense=0.8)
    b = _cand("c2", "d2", "meal cap", "h2", dense=0.7)
    b_bm = _cand("c2", "d2", "meal cap", "h2", bm25=5.0)
    c_bm = _cand("c3", "d3", "vpn token", "h3", bm25=4.0)

    fused = reciprocal_rank_fusion([a, b], [b_bm, c_bm], rrf_k=60)
    assert [x.chunk_id for x in fused] == ["c2", "c1", "c3"]
    assert fused[0].sources == ["dense", "bm25"]
    assert round(fused[0].rrf_score, 6) == round((1 / 62) + (1 / 61), 6)


def test_heuristic_query_understanding_skips_llm():
    simple = analyze_query("What is the 2026 policy for SEV-1 incidents?", use_llm_rewrite=False)
    assert simple.used_llm is False
    assert simple.is_complex is False
    assert "2026" in simple.entities_and_terms
    assert "SEV-1" in simple.entities_and_terms

    complex_q = analyze_query("Compare the leave policies in 2024 and 2026 handbooks", use_llm_rewrite=False)
    assert complex_q.is_complex is True
    assert complex_q.used_llm is False


def test_context_selector_deduplicates_enforces_budget_and_assigns_ids():
    cands = [
        _cand("c1", "d1", "alpha " * 30, "dup"),
        _cand("c2", "d1", "alpha " * 30, "dup"),  # duplicate content hash
        _cand("c3", "d2", "beta " * 30, "h3"),
        _cand("c4", "d3", "gamma " * 30, "h4"),
    ]
    selected = select_context_chunks(cands, max_chunks=3, token_budget=100)
    assert len(selected) == 2
    assert [c.citation_id for c in selected] == ["C1", "C2"]
    assert selected[0].chunk_id == "c1"
    assert selected[1].chunk_id == "c3"
