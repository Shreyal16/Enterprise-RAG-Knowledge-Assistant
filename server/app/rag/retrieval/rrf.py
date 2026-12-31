from __future__ import annotations

from app.rag.retrieval.types import RetrievedCandidate


def reciprocal_rank_fusion(
    dense_results: list[RetrievedCandidate],
    bm25_results: list[RetrievedCandidate],
    *,
    rrf_k: int = 60,
    limit: int | None = None,
) -> list[RetrievedCandidate]:
    """Fuse dense and lexical ranked lists via Reciprocal Rank Fusion (RRF).

    Score(d) = sum(1 / (rrf_k + rank_i(d))) across retrievers where d appears.
    Deduplicates by chunk_id while preserving both component scores, ranks, and sources.
    """
    fused: dict[str, RetrievedCandidate] = {}

    for rank, cand in enumerate(dense_results, start=1):
        entry = RetrievedCandidate(
            chunk_id=cand.chunk_id,
            document_id=cand.document_id,
            document_name=cand.document_name,
            page_number=cand.page_number,
            page_end=cand.page_end,
            section_heading=cand.section_heading,
            chunk_type=cand.chunk_type,
            extracted_text=cand.extracted_text,
            content_hash=cand.content_hash,
            visibility=cand.visibility,
            owner_id=cand.owner_id,
            dense_score=cand.dense_score,
            dense_rank=cand.dense_rank or rank,
            rrf_score=1.0 / (rrf_k + rank),
            sources=["dense"],
            ocr_meta=cand.ocr_meta,
        )
        fused[cand.chunk_id] = entry

    for rank, cand in enumerate(bm25_results, start=1):
        contrib = 1.0 / (rrf_k + rank)
        existing = fused.get(cand.chunk_id)
        if existing is not None:
            existing.bm25_score = cand.bm25_score
            existing.bm25_rank = cand.bm25_rank or rank
            existing.rrf_score = (existing.rrf_score or 0.0) + contrib
            if "bm25" not in existing.sources:
                existing.sources.append("bm25")
            if existing.ocr_meta is None and cand.ocr_meta is not None:
                existing.ocr_meta = cand.ocr_meta
        else:
            fused[cand.chunk_id] = RetrievedCandidate(
                chunk_id=cand.chunk_id,
                document_id=cand.document_id,
                document_name=cand.document_name,
                page_number=cand.page_number,
                page_end=cand.page_end,
                section_heading=cand.section_heading,
                chunk_type=cand.chunk_type,
                extracted_text=cand.extracted_text,
                content_hash=cand.content_hash,
                visibility=cand.visibility,
                owner_id=cand.owner_id,
                bm25_score=cand.bm25_score,
                bm25_rank=cand.bm25_rank or rank,
                rrf_score=contrib,
                sources=["bm25"],
                ocr_meta=cand.ocr_meta,
            )

    ordered = sorted(
        fused.values(),
        key=lambda c: (c.rrf_score or 0.0, -(c.dense_rank or 9999), -(c.bm25_rank or 9999)),
        reverse=True,
    )
    return ordered[:limit] if limit is not None else ordered
