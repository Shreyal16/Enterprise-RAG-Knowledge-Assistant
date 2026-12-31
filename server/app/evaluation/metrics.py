from __future__ import annotations

import math
from collections.abc import Sequence


def _norm_names(names: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for n in names or []:
        low = str(n).strip().lower()
        if low and low not in seen:
            seen.add(low)
            out.append(low)
    return out


def compute_recall_at_k(retrieved_docs: Sequence[str], expected_docs: Sequence[str]) -> float | None:
    """Fraction of expected source documents present anywhere in retrieved ranking."""
    exp = set(_norm_names(expected_docs))
    if not exp:
        return None
    ret = set(_norm_names(retrieved_docs))
    return round(len(exp & ret) / len(exp), 4)


def compute_context_precision(retrieved_docs: Sequence[str], expected_docs: Sequence[str]) -> float | None:
    """Average Precision (AP@K) over the deduplicated retrieved document ranking."""
    exp = set(_norm_names(expected_docs))
    if not exp:
        return None
    ret = _norm_names(retrieved_docs)
    if not ret:
        return 0.0
    hits = 0
    precision_sum = 0.0
    for rank, doc in enumerate(ret, start=1):
        if doc in exp:
            hits += 1
            precision_sum += hits / rank
    if hits == 0:
        return 0.0
    return round(precision_sum / min(len(exp), len(ret)), 4)


def compute_mrr(retrieved_docs: Sequence[str], expected_docs: Sequence[str]) -> float | None:
    """Mean Reciprocal Rank component for a single query (1 / rank of first relevant doc)."""
    exp = set(_norm_names(expected_docs))
    if not exp:
        return None
    ret = _norm_names(retrieved_docs)
    for rank, doc in enumerate(ret, start=1):
        if doc in exp:
            return round(1.0 / rank, 4)
    return 0.0


def compute_ndcg_at_k(retrieved_docs: Sequence[str], expected_docs: Sequence[str]) -> float | None:
    """Binary-relevance Normalized Discounted Cumulative Gain over deduplicated doc ranking."""
    exp = set(_norm_names(expected_docs))
    if not exp:
        return None
    ret = _norm_names(retrieved_docs)
    if not ret:
        return 0.0
    dcg = 0.0
    for rank, doc in enumerate(ret, start=1):
        if doc in exp:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(exp), len(ret))
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, ideal_hits + 1))
    return round(dcg / idcg, 4) if idcg > 0 else 0.0


def compute_key_fact_recall(text: str, expected_facts: Sequence[str]) -> float | None:
    """Fraction of expected literal facts/numbers present in answer or retrieved context."""
    facts = [str(f).strip().lower() for f in (expected_facts or []) if str(f).strip()]
    if not facts:
        return None
    low = (text or "").lower()
    hits = sum(1 for f in facts if f in low)
    return round(hits / len(facts), 4)


def compute_citation_validity_rate(
    valid_citations: Sequence[dict],
    retrieved_chunk_ids: Sequence[str],
    invalid_citation_ids: Sequence[str],
) -> float | None:
    """Fraction of emitted citation tags that map to actual retrieved chunks."""
    ret_ids = set(str(cid) for cid in (retrieved_chunk_ids or []))
    valid_count = sum(1 for c in (valid_citations or []) if str(c.get("chunk_id")) in ret_ids)
    invalid_count = len(invalid_citation_ids or [])
    total = valid_count + invalid_count
    if total == 0:
        return None
    return round(valid_count / total, 4)


def compute_abstention_correct(expected_unanswerable: bool, abstained: bool) -> float:
    return 1.0 if bool(expected_unanswerable) == bool(abstained) else 0.0


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float | None:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return None
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(a * a for a in vec_a))
    nb = math.sqrt(sum(b * b for b in vec_b))
    if na == 0.0 or nb == 0.0:
        return None
    # Clamp cosine to [0, 1] for relevancy scoring
    return round(max(0.0, min(1.0, dot / (na * nb))), 4)
