from __future__ import annotations

import abc
import logging
import time
from dataclasses import dataclass

from app.core.config import Settings, get_settings
from app.core.gpu_manager import get_gpu_manager, is_oom_error
from app.rag.retrieval.types import RetrievedCandidate

logger = logging.getLogger(__name__)


@dataclass
class RerankResult:
    candidates: list[RetrievedCandidate]
    device_used: str
    device_reason: str
    load_ms: float
    infer_ms: float


class Reranker(abc.ABC):
    model_name: str

    @abc.abstractmethod
    def rerank(
        self,
        query: str,
        candidates: list[RetrievedCandidate],
        *,
        top_n: int | None = None,
        min_score: float | None = None,
    ) -> RerankResult:
        raise NotImplementedError


class CrossEncoderReranker(Reranker):
    """Local Sentence Transformers CrossEncoder reranker.

    Follows the shared GPU execution policy:
    - Acquires SharedGpuResourceManager lock so it never contends with Ollama in 4GB VRAM.
    - Prefers CUDA when free VRAM >= RERANKER_MIN_FREE_VRAM_MIB.
    - Logs explicit reason on any CPU fallback or OOM retry (never silent).
    - Releases model & calls torch.cuda.empty_cache() when RERANKER_UNLOAD_AFTER_USE=true.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.model_name = self.settings.reranker_model
        self.cache_dir = self.settings.reranker_cache_dir
        self.batch_size = max(1, self.settings.reranker_batch_size)

    def _run_on_device(self, device: str, query: str, pairs: list[tuple[str, str]]) -> tuple[list[float], float, float]:
        import torch
        from sentence_transformers import CrossEncoder

        t0 = time.perf_counter()
        model = CrossEncoder(
            self.model_name,
            device=device,
            cache_folder=self.cache_dir,
        )
        load_ms = (time.perf_counter() - t0) * 1000.0
        try:
            t1 = time.perf_counter()
            raw_scores = model.predict(pairs, batch_size=self.batch_size, show_progress_bar=False)
            infer_ms = (time.perf_counter() - t1) * 1000.0
            scores = [float(s) for s in raw_scores]
            return scores, load_ms, infer_ms
        finally:
            if self.settings.reranker_unload_after_use:
                del model
                if device == "cuda" and torch.cuda.is_available():
                    torch.cuda.empty_cache()

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedCandidate],
        *,
        top_n: int | None = None,
        min_score: float | None = None,
    ) -> RerankResult:
        if not candidates:
            return RerankResult(candidates=[], device_used="none", device_reason="No candidates", load_ms=0.0, infer_ms=0.0)

        gpu_mgr = get_gpu_manager()
        device, reason = gpu_mgr.choose_reranker_device()
        pairs = [(query, c.extracted_text) for c in candidates]
        threshold = self.settings.min_rerank_score_threshold if min_score is None else min_score

        with gpu_mgr.acquire("reranking"):
            try:
                scores, load_ms, infer_ms = self._run_on_device(device, query, pairs)
            except Exception as exc:
                if device == "cuda" and is_oom_error(exc):
                    reason = f"CUDA OOM during reranking ({exc}); retrying transparently on CPU"
                    logger.warning(reason)
                    device = "cpu"
                    scores, load_ms, infer_ms = self._run_on_device("cpu", query, pairs)
                else:
                    raise

        for cand, sc in zip(candidates, scores):
            cand.rerank_score = sc

        ordered = sorted(candidates, key=lambda c: c.rerank_score if c.rerank_score is not None else -1e9, reverse=True)
        filtered = [c for c in ordered if (c.rerank_score is None or c.rerank_score >= threshold)]
        # Keep top candidate even if all scores fall below threshold so caller can inspect diagnostics
        if not filtered and ordered:
            filtered = ordered[:1]
        if top_n is not None:
            filtered = filtered[:top_n]

        return RerankResult(
            candidates=filtered,
            device_used=device,
            device_reason=reason,
            load_ms=round(load_ms, 1),
            infer_ms=round(infer_ms, 1),
        )


def get_reranker(settings: Settings | None = None) -> Reranker:
    return CrossEncoderReranker(settings)
