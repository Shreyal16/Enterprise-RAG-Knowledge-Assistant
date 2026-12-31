from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.rag.reranking.cross_encoder import get_reranker
from app.rag.retrieval.bm25 import get_bm25_retriever
from app.rag.retrieval.context_selector import select_context_chunks
from app.rag.retrieval.dense import QdrantDenseRetriever
from app.rag.retrieval.query_understanding import QueryAnalysis, analyze_query
from app.rag.retrieval.rrf import reciprocal_rank_fusion
from app.rag.retrieval.types import RetrievedCandidate


@dataclass
class RetrievalConfig:
    dense_top_k: int | None = None
    bm25_top_k: int | None = None
    rrf_k: int | None = None
    rerank_candidate_count: int | None = None
    rerank_enabled: bool = True
    final_context_count: int | None = None
    min_similarity_threshold: float | None = None
    min_rerank_score_threshold: float | None = None
    context_token_budget: int = 1200
    use_llm_rewrite: bool = False
    document_ids: list[uuid.UUID] | None = None


@dataclass
class HybridRetrievalResult:
    analysis: QueryAnalysis
    dense_results: list[RetrievedCandidate]
    bm25_results: list[RetrievedCandidate]
    rrf_results: list[RetrievedCandidate]
    reranked_results: list[RetrievedCandidate]
    selected_context: list[RetrievedCandidate]
    bm25_meta: dict[str, Any]
    reranker_device: str
    reranker_reason: str
    timings_ms: dict[str, float]

    def to_diagnostics_dict(self) -> dict[str, Any]:
        return {
            "query": self.analysis.original_query,
            "search_query": self.analysis.search_query,
            "subqueries": self.analysis.subqueries,
            "entities_and_terms": self.analysis.entities_and_terms,
            "is_complex": self.analysis.is_complex,
            "used_llm_rewrite": self.analysis.used_llm,
            "bm25_meta": self.bm25_meta,
            "reranker_device": self.reranker_device,
            "reranker_reason": self.reranker_reason,
            "timings_ms": self.timings_ms,
            "counts": {
                "dense": len(self.dense_results),
                "bm25": len(self.bm25_results),
                "rrf": len(self.rrf_results),
                "reranked": len(self.reranked_results),
                "selected": len(self.selected_context),
            },
            "selected_context": [c.to_dict() for c in self.selected_context],
            "reranked_results": [c.to_dict() for c in self.reranked_results],
            "rrf_results": [c.to_dict() for c in self.rrf_results],
            "dense_results": [c.to_dict() for c in self.dense_results],
            "bm25_results": [c.to_dict() for c in self.bm25_results],
        }


def run_hybrid_retrieval(
    db: Session,
    *,
    query: str,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    config: RetrievalConfig | None = None,
    settings: Settings | None = None,
) -> HybridRetrievalResult:
    cfg = settings or get_settings()
    rc = config or RetrievalConfig()
    timings: dict[str, float] = {}
    t_all = time.perf_counter()

    # 1. Query understanding (heuristic default; LLM rewrite opt-in)
    t0 = time.perf_counter()
    analysis = analyze_query(query, use_llm_rewrite=rc.use_llm_rewrite, settings=cfg)
    timings["query_understanding"] = round((time.perf_counter() - t0) * 1000, 1)

    search_q = analysis.search_query
    dense_k = rc.dense_top_k or cfg.dense_top_k
    bm25_k = rc.bm25_top_k or cfg.bm25_top_k
    rrf_k = rc.rrf_k or cfg.rrf_k
    rerank_n = rc.rerank_candidate_count or cfg.rerank_candidate_count
    final_k = rc.final_context_count or cfg.final_context_count

    # 2. Dense retrieval (Qdrant + canonical PG text + workspace/visibility auth)
    t0 = time.perf_counter()
    dense_hits = QdrantDenseRetriever(cfg).search(
        db,
        query=search_q,
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        top_k=dense_k,
        min_similarity=rc.min_similarity_threshold,
        document_ids=rc.document_ids,
    )
    timings["dense"] = round((time.perf_counter() - t0) * 1000, 1)

    # 3. Lexical BM25 retrieval (PG-backed + durable generation reconciliation)
    t0 = time.perf_counter()
    bm25_hits, bm25_meta = get_bm25_retriever().search(
        db,
        query=search_q,
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        top_k=bm25_k,
        document_ids=rc.document_ids,
    )
    timings["bm25"] = round((time.perf_counter() - t0) * 1000, 1)

    # 4. Reciprocal Rank Fusion
    t0 = time.perf_counter()
    rrf_hits = reciprocal_rank_fusion(dense_hits, bm25_hits, rrf_k=rrf_k, limit=rerank_n)
    timings["rrf"] = round((time.perf_counter() - t0) * 1000, 1)

    # 5. Local CrossEncoder reranking (CUDA-first, logged fallback)
    if rc.rerank_enabled and rrf_hits:
        t0 = time.perf_counter()
        rr_res = get_reranker(cfg).rerank(
            query,
            rrf_hits,
            top_n=rerank_n,
            min_score=rc.min_rerank_score_threshold,
        )
        reranked = rr_res.candidates
        rr_device = rr_res.device_used
        rr_reason = rr_res.device_reason
        timings["rerank_load"] = rr_res.load_ms
        timings["rerank_infer"] = rr_res.infer_ms
        timings["rerank_total"] = round((time.perf_counter() - t0) * 1000, 1)
    else:
        reranked = list(rrf_hits)
        rr_device = "disabled"
        rr_reason = "Reranking disabled by request" if not rc.rerank_enabled else "No candidates"
        timings["rerank_total"] = 0.0

    # 6. Context selection (dedup, token budget, multi-doc diversity, C1..Cn IDs)
    t0 = time.perf_counter()
    selected = select_context_chunks(
        reranked,
        max_chunks=final_k,
        token_budget=rc.context_token_budget,
    )
    timings["context_selection"] = round((time.perf_counter() - t0) * 1000, 1)
    timings["total"] = round((time.perf_counter() - t_all) * 1000, 1)

    return HybridRetrievalResult(
        analysis=analysis,
        dense_results=dense_hits,
        bm25_results=bm25_hits,
        rrf_results=rrf_hits,
        reranked_results=reranked,
        selected_context=selected,
        bm25_meta=bm25_meta,
        reranker_device=rr_device,
        reranker_reason=rr_reason,
        timings_ms=timings,
    )
