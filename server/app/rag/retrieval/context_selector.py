from __future__ import annotations

from app.ingestion.chunker import estimate_tokens
from app.rag.retrieval.types import RetrievedCandidate


def select_context_chunks(
    candidates: list[RetrievedCandidate],
    *,
    max_chunks: int = 5,
    token_budget: int = 1200,
    max_per_document: int = 3,
) -> list[RetrievedCandidate]:
    """Select diverse, deduplicated evidence chunks respecting context budget.

    Assigns stable citation identifiers C1..Cn for grounded generation & validation.
    """
    selected: list[RetrievedCandidate] = []
    seen_hashes: set[str] = set()
    per_doc: dict[str, int] = {}
    used_tokens = 0

    # First pass: honor diversity cap per document
    overflow: list[RetrievedCandidate] = []
    for cand in candidates:
        if len(selected) >= max_chunks:
            break
        if cand.content_hash in seen_hashes:
            continue
        doc_count = per_doc.get(cand.document_id, 0)
        if doc_count >= max_per_document:
            overflow.append(cand)
            continue
        toks = estimate_tokens(cand.extracted_text)
        if selected and used_tokens + toks > token_budget:
            continue
        selected.append(cand)
        seen_hashes.add(cand.content_hash)
        per_doc[cand.document_id] = doc_count + 1
        used_tokens += toks

    # Second pass: fill remaining budget if we still have room
    for cand in overflow:
        if len(selected) >= max_chunks:
            break
        if cand.content_hash in seen_hashes:
            continue
        toks = estimate_tokens(cand.extracted_text)
        if selected and used_tokens + toks > token_budget:
            continue
        selected.append(cand)
        seen_hashes.add(cand.content_hash)
        used_tokens += toks

    for idx, cand in enumerate(selected, start=1):
        cand.citation_id = f"C{idx}"
    return selected
