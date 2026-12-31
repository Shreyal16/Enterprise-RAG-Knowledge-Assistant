from __future__ import annotations

from app.evaluation.evaluator import _clamp_score, _safe_parse_json
from app.evaluation.metrics import (
    compute_abstention_correct,
    compute_citation_validity_rate,
    compute_context_precision,
    compute_key_fact_recall,
    compute_mrr,
    compute_ndcg_at_k,
    compute_recall_at_k,
    cosine_similarity,
)


def test_deterministic_ir_metrics():
    retrieved = ["a.md", "b.md", "c.md", "a.md"]  # duplicate doc handled cleanly
    expected = ["a.md", "c.md"]

    assert compute_recall_at_k(retrieved, expected) == 1.0
    assert compute_mrr(retrieved, expected) == 1.0
    assert compute_context_precision(retrieved, expected) == 0.8333  # (1/1 + 2/3) / 2
    assert compute_ndcg_at_k(retrieved, expected) > 0.9

    # Miss case
    assert compute_recall_at_k(["x.md"], expected) == 0.0
    assert compute_mrr(["x.md", "c.md"], expected) == 0.5
    assert compute_context_precision([], expected) == 0.0


def test_citation_validity_fact_recall_abstention_and_cosine():
    cites = [{"chunk_id": "c1"}, {"chunk_id": "c2"}]
    assert compute_citation_validity_rate(cites, ["c1", "c2", "c3"], ["C99"]) == 0.6667
    assert compute_citation_validity_rate(cites, ["c1", "c2"], []) == 1.0
    assert compute_citation_validity_rate([], [], []) is None

    assert compute_key_fact_recall("Leave is 20 days and 12 weeks.", ["20", "12", "16"]) == 0.6667
    assert compute_abstention_correct(True, True) == 1.0
    assert compute_abstention_correct(True, False) == 0.0
    assert compute_abstention_correct(False, False) == 1.0

    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([], [1.0]) is None


def test_judge_json_parser_and_score_clamping():
    raw = 'Here is the result: {"faithfulness": 0.9, "factual_correctness": 8, "rationale": "Grounded."}'
    parsed = _safe_parse_json(raw)
    assert parsed is not None
    assert _clamp_score(parsed["faithfulness"]) == 0.9
    assert _clamp_score(parsed["factual_correctness"]) == 0.8  # 0-10 normalized to 0-1
    assert _clamp_score(1.5) == 1.0
    assert _clamp_score(-0.2) == 0.0
    assert _safe_parse_json("not json at all") is None
