from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

import httpx

from app.core.config import Settings, get_settings
from app.core.gpu_manager import get_gpu_manager

logger = logging.getLogger(__name__)

IDENTIFIER_PATTERN = re.compile(r"\b(?:[A-Z]{2,}[A-Z0-9]*[-_][A-Z0-9\-_]+|(?:19|20)\d{2})\b")
COMPLEX_KEYWORDS = (
    "compare",
    "difference",
    "changed",
    "contradict",
    "conflict",
    "versus",
    " vs ",
    "across",
    "summarize",
    "all documents",
)


@dataclass
class QueryAnalysis:
    original_query: str
    search_query: str
    subqueries: list[str] = field(default_factory=list)
    entities_and_terms: list[str] = field(default_factory=list)
    is_complex: bool = False
    used_llm: bool = False


def analyze_query(
    query: str,
    *,
    use_llm_rewrite: bool = False,
    settings: Settings | None = None,
) -> QueryAnalysis:
    """Lightweight heuristic query analysis with optional local Qwen3 (think: false) rewriting."""
    cfg = settings or get_settings()
    cleaned = " ".join(query.split()).strip()
    lower = f" {cleaned.lower()} "
    entities = sorted(set(IDENTIFIER_PATTERN.findall(cleaned)))
    is_complex = any(kw in lower for kw in COMPLEX_KEYWORDS) or len(cleaned.split()) > 24

    analysis = QueryAnalysis(
        original_query=cleaned,
        search_query=cleaned,
        subqueries=[cleaned],
        entities_and_terms=entities,
        is_complex=is_complex,
        used_llm=False,
    )

    # Never invoke Qwen3 for simple factual queries unless explicitly requested
    if not use_llm_rewrite:
        return analysis

    gpu_mgr = get_gpu_manager()
    prompt = (
        "Rewrite the user's question into a concise keyword-rich retrieval query and "
        "optional subqueries if it asks for comparison across multiple documents.\n"
        'Respond strictly in JSON: {"search_query": "...", "subqueries": ["..."]}\n\n'
        f"Question: {cleaned}"
    )
    try:
        with gpu_mgr.acquire("query_rewrite"):
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    f"{cfg.ollama_base_url.rstrip('/')}/api/generate",
                    json={
                        "model": cfg.llm_model,
                        "prompt": prompt,
                        "stream": False,
                        "think": False,
                        "format": "json",
                        "keep_alive": "2m",
                        "options": {"num_ctx": 1024, "temperature": 0.1, "num_predict": 140},
                    },
                )
                resp.raise_for_status()
                raw = (resp.json().get("response") or "").strip()
        parsed = json.loads(raw)
        rw = str(parsed.get("search_query") or "").strip()
        subs = [str(s).strip() for s in (parsed.get("subqueries") or []) if str(s).strip()]
        if rw:
            analysis.search_query = rw
        if subs:
            analysis.subqueries = subs[:4]
        analysis.used_llm = True
    except Exception as exc:
        logger.warning("Optional LLM query rewrite failed (using original query): %s", exc)
    return analysis
