from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.rag.reasoning.multi_doc import (
    MultiDocPlan,
    MultiDocRetrievalResult,
    _select_balanced_evidence,
    build_multi_doc_plan,
    build_multi_doc_prompt,
    detect_multi_doc_intent,
    detect_potential_numeric_differences,
)
from app.rag.retrieval.types import RetrievedCandidate


def _doc(name: str, status: str = "INDEXED"):
    return SimpleNamespace(id=uuid.uuid4(), filename=name, status=status)


def _cand(doc_id: str, doc_name: str, page: int, text: str, rerank: float = 1.0, cid: str | None = None) -> RetrievedCandidate:
    return RetrievedCandidate(
        chunk_id=str(uuid.uuid4()),
        document_id=doc_id,
        document_name=doc_name,
        page_number=page,
        page_end=page,
        section_heading=None,
        chunk_type="text",
        extracted_text=text,
        content_hash=str(uuid.uuid4()),
        visibility="workspace",
        owner_id="u-1",
        rerank_score=rerank,
        citation_id=cid,
    )


def test_detect_multi_doc_intent_modes_independently():
    assert detect_multi_doc_intent("Compare the leave policies in 2024, 2025 and 2026 handbooks") in {"comparison", "version_diff"}
    assert detect_multi_doc_intent("Compare alpha spec and beta spec") == "comparison"
    assert detect_multi_doc_intent("Identify contradictions between the two specs") == "conflict_detection"
    assert detect_multi_doc_intent("What changed between v1 and v2 of the API specification?") == "version_diff"
    assert detect_multi_doc_intent("Summarize the most important findings from five research papers") == "synthesis"
    assert detect_multi_doc_intent("What is the meal reimbursement cap?") == "single"
    assert detect_multi_doc_intent("Compare 2024 and 2025 handbooks", mode="single") == "single"
    assert detect_multi_doc_intent("Tell me about leave", mode="multi") == "comparison"


def test_unrelated_metrics_with_same_units_do_not_produce_false_differences():
    c1 = _cand(
        "d1",
        "handbook_2025.md",
        1,
        "Full-time employees receive 15 days of annual vacation leave. Carryover limit is 5 days.",
        cid="C1",
    )
    c2 = _cand(
        "d2",
        "handbook_2026.md",
        1,
        "Full-time employees receive 15 days of annual vacation leave. Bereavement leave is 3 days. Carryover limit is 5 days.",
        cid="C2",
    )
    diffs = detect_potential_numeric_differences([c1, c2])
    assert diffs == [], f"Expected zero false numeric differences across unrelated metrics, got {diffs}"


def test_version_change_vs_genuine_simultaneous_contradiction_and_dates():
    # Policy change across distinct versions (2024 vs 2025 vs 2026) -> version_change
    v24 = _cand("d1", "handbook_2024.md", 1, "Effective 2024-01-01. Full-time employees receive 15 days of annual vacation leave.", cid="C1")
    v25 = _cand("d2", "handbook_2025.md", 1, "Effective 2025-01-01. Full-time employees receive 20 days of annual vacation leave.", cid="C2")
    ver_diffs = detect_potential_numeric_differences([v24, v25])
    assert len(ver_diffs) == 1
    assert ver_diffs[0].classification == "version_change"
    assert ver_diffs[0].effective_periods == ["2024-01-01", "2025-01-01"]
    assert all(v["evidence_excerpt"] for v in ver_diffs[0].values_by_doc)

    # Genuine simultaneous contradiction (same effective date 2026-01-01) -> potential_contradiction
    s1 = _cand("s1", "api_spec_a_2026.md", 2, "Effective 2026-01-01. Default request timeout is 30 seconds.", cid="C1")
    s2 = _cand("s2", "api_spec_b_2026.md", 4, "Effective 2026-01-01. Default request timeout is 60 seconds.", cid="C2")
    con_diffs = detect_potential_numeric_differences([s1, s2])
    assert len(con_diffs) == 1
    assert con_diffs[0].classification == "potential_contradiction"
    assert con_diffs[0].metric_key == "api_timeout"
    assert con_diffs[0].values_by_doc[0]["document_name"] == "api_spec_a_2026.md"
    assert con_diffs[0].values_by_doc[1]["document_name"] == "api_spec_b_2026.md"


def test_build_multi_doc_plan_tracks_missing_years_unindexed_and_scope():
    d24 = _doc("handbook_2024.pdf", "INDEXED")
    d25 = _doc("handbook_2025.pdf", "INDEXED")
    d26_fail = _doc("handbook_2026.pdf", "FAILED")
    unrelated_2026 = _doc("api_spec_a_2026.md", "INDEXED")

    plan = build_multi_doc_plan(
        "Compare the employee leave policies in 2024, 2025, 2026 and 2027 handbooks.",
        [d24, d25, unrelated_2026],
        all_accessible_docs=[d24, d25, d26_fail, unrelated_2026],
        inaccessible_requested_count=1,
    )
    assert plan.is_multi_doc is True
    assert set(plan.target_document_names) == {"handbook_2024.pdf", "handbook_2025.pdf"}
    assert "api_spec_a_2026.md" not in plan.target_document_names
    assert plan.missing_years == ["2027"]
    assert plan.unindexed_document_names == ["handbook_2026.pdf"]
    assert plan.available_document_count == 4
    assert plan.indexed_document_count == 3
    assert plan.inaccessible_requested_count == 1

    # Explicit user-selected scope restricts strictly to chosen docs
    scoped = build_multi_doc_plan(
        "Compare these policies",
        [d24, d25],
        explicit_doc_ids=[d24.id],
        all_accessible_docs=[d24, d25],
    )
    assert scoped.explicit_scope_used is True
    assert scoped.target_document_names == ["handbook_2024.pdf"]


def test_5_stage_coverage_requires_supported_citations_not_just_retrieval():
    c1 = _cand("d1", "doc_a.md", 1, "Policy A 15 days annual vacation leave.", cid="C1")
    c2 = _cand("d2", "doc_b.md", 1, "Policy B 20 days annual vacation leave.", cid="C2")
    plan = MultiDocPlan(
        is_multi_doc=True,
        intent="comparison",
        subqueries=["vacation"],
        target_document_ids=[uuid.uuid4(), uuid.uuid4()],
        target_document_names=["doc_a.md", "doc_b.md"],
        requested_document_names=["doc_a.md", "doc_b.md"],
        available_document_count=2,
        indexed_document_count=2,
    )
    md_res = MultiDocRetrievalResult(
        plan=plan,
        selected_context=[c1, c2],
        evidence_by_document={},
        covered_document_ids=["d1", "d2"],
        covered_document_names=["doc_a.md", "doc_b.md"],
        accessible_document_count=2,
        uncovered_document_names=[],
        coverage_complete=True,
        potential_conflicts=[],
        bm25_meta={},
        reranker_device="cuda",
        reranker_reason="",
        timings_ms={},
        recommended_num_ctx=2048,
    )
    # Retrieved both, but ONLY doc_a.md actually cited -> NOT complete!
    partial = md_res.build_coverage_report(supported_doc_names=["doc_a.md"])
    assert partial["coverage_complete"] is False
    assert partial["retrieved_documents"] == ["doc_a.md", "doc_b.md"]
    assert partial["supported_documents"] == ["doc_a.md"]
    assert partial["unsupported_retrieved_documents"] == ["doc_b.md"]

    # Both retrieved AND supported -> COMPLETE!
    full = md_res.build_coverage_report(supported_doc_names=["doc_a.md", "doc_b.md"])
    assert full["coverage_complete"] is True


def test_balanced_selection_and_prompt_distinguishes_version_change_and_contradiction():
    c1 = _cand("d1", "handbook_2024.md", 1, "Full-time employees receive 15 days of annual vacation leave in 2024.", rerank=5.0)
    c2 = _cand("d1", "handbook_2024.md", 2, "Extra note 2024.", rerank=4.9)
    c3 = _cand("d2", "handbook_2025.md", 1, "Full-time employees receive 20 days of annual vacation leave in 2025.", rerank=4.2)
    c4 = _cand("d3", "handbook_2026.md", 1, "Full-time employees receive 22 days of annual vacation leave in 2026.", rerank=3.8)
    selected = _select_balanced_evidence({"d1": [c1, c2], "d2": [c3], "d3": [c4]}, max_total_chunks=3, max_per_doc=2)
    assert {c.document_name for c in selected} == {"handbook_2024.md", "handbook_2025.md", "handbook_2026.md"}
    assert [c.citation_id for c in selected] == ["C1", "C2", "C3"]

    plan = MultiDocPlan(
        is_multi_doc=True,
        intent="version_diff",
        subqueries=["vacation 2024", "vacation 2025", "vacation 2026"],
        missing_years=["2027"],
    )
    md_res = MultiDocRetrievalResult(
        plan=plan,
        selected_context=selected,
        evidence_by_document={},
        covered_document_ids=["d1", "d2", "d3"],
        covered_document_names=["handbook_2024.md", "handbook_2025.md", "handbook_2026.md"],
        accessible_document_count=3,
        uncovered_document_names=[],
        coverage_complete=False,
        potential_conflicts=detect_potential_numeric_differences(selected),
        bm25_meta={},
        reranker_device="cuda",
        reranker_reason="",
        timings_ms={},
        recommended_num_ctx=4096,
    )
    sys_p, usr_p = build_multi_doc_prompt(question="Compare 2024-2027 leave.", evidence=selected, multi_doc_result=md_res)
    assert "Potential Numeric Differences" in usr_p
    assert "[Version Change]" in usr_p
    assert "missing from workspace: 2027" in usr_p
    assert "distinguish policy changes across versions" in sys_p
