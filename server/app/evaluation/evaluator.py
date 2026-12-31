from __future__ import annotations

import importlib.util
import json
import logging
import re
import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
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
from app.rag.citations.validator import validate_and_build_citations
from app.rag.embeddings.provider import get_embedding_provider
from app.rag.generation.ollama_manager import get_model_manager
from app.rag.generation.prompt_builder import ABSTENTION_FALLBACK, build_grounded_prompt
from app.rag.reasoning.multi_doc import (
    build_multi_doc_plan,
    build_multi_doc_prompt,
    list_accessible_workspace_documents,
    run_multi_doc_retrieval,
)
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval

logger = logging.getLogger(__name__)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def get_evaluation_capabilities(settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    ragas_installed = importlib.util.find_spec("ragas") is not None
    return {
        "offline_only": True,
        "hosted_apis_used": False,
        "ragas_installed": ragas_installed,
        "evaluator_engine": "ragas_local" if ragas_installed else "local_ollama_judge",
        "llm_judge_model": cfg.llm_model,
        "embedding_model": cfg.embedding_model,
        "limitations": [
            "All evaluation runs 100% locally on your GPU/CPU with zero hosted LLM judges.",
            "Hallucination/faithfulness detection via a 4B quantized local judge is heuristic, not infallible.",
            "Deterministic IR metrics (Recall@K, MRR, NDCG@K, Citation Validity, Abstention Accuracy) provide reproducible baselines independent of LLM judging.",
            (
                "Ragas is installed and can run with local adapters."
                if ragas_installed
                else "The optional 'ragas' Python package is not installed in .venv to keep CUDA PyTorch clean; equivalent local Qwen3-4B-Q3 judge + nomic-embed-text similarity metrics are executed directly."
            ),
        ],
    }


def _safe_parse_json(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = _JSON_OBJ_RE.search(text)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _clamp_score(val: Any) -> float | None:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if 2.0 <= f <= 10.0 and f.is_integer():
        f = f / 10.0
    return round(max(0.0, min(1.0, f)), 4)


def _judge_faithfulness_and_correctness(
    *,
    question: str,
    answer: str,
    evidence_text: str,
    reference_answer: str | None,
    settings: Settings,
) -> dict[str, Any]:
    """Use local Qwen3 4B Q3_K_M (think=False, temp=0.0) to score grounding & factual correctness."""
    system = (
        "You are a strict local RAG evaluation grader. "
        "Respond with ONLY a single valid JSON object and NO markdown fences or extra text."
    )
    ref_section = (
        f"\nReference Answer:\n{reference_answer}\n"
        if reference_answer
        else "\nReference Answer: (not provided)\n"
    )
    user = (
        f"Question: {question}\n\n"
        f"Retrieved Evidence:\n{evidence_text[:2800]}\n\n"
        f"Assistant Answer:\n{answer[:1200]}\n"
        f"{ref_section}\n"
        "Score on a 0.0 to 1.0 scale:\n"
        '- "faithfulness": fraction of factual claims in Assistant Answer strictly supported by Retrieved Evidence.\n'
        '- "factual_correctness": agreement with Reference Answer (null if no reference provided).\n'
        '- "rationale": one concise sentence explaining the score.\n'
        'Return JSON: {"faithfulness": 0.0, "factual_correctness": null, "rationale": "..."}'
    )
    try:
        res = get_model_manager(settings).generate_text(
            system_prompt=system,
            user_prompt=user,
            temperature=0.0,
            max_tokens=200,
            think=False,
        )
        parsed = _safe_parse_json(res.get("text", ""))
        if not parsed:
            return {"faithfulness": None, "factual_correctness": None, "rationale": "Judge output was not valid JSON."}
        fc = _clamp_score(parsed.get("factual_correctness")) if reference_answer else None
        return {
            "faithfulness": _clamp_score(parsed.get("faithfulness")),
            "factual_correctness": fc,
            "rationale": str(parsed.get("rationale") or "")[:300],
        }
    except Exception as exc:
        logger.warning("Local judge failed: %s", exc)
        return {"faithfulness": None, "factual_correctness": None, "rationale": f"Judge error: {exc}"}


def _mean(values: list[float | None]) -> float | None:
    clean = [v for v in values if v is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 4)


def evaluate_dataset(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    items: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute a complete local RAG evaluation run across dataset items."""
    cfg = settings or get_settings()
    run_cfg = dict(config or {})
    rerank_enabled = bool(run_cfg.get("rerank_enabled", True))
    use_llm_judge = bool(run_cfg.get("use_llm_judge", True))
    dense_top_k = int(run_cfg.get("dense_top_k", cfg.dense_top_k))
    bm25_top_k = int(run_cfg.get("bm25_top_k", cfg.bm25_top_k))
    final_context_count = int(run_cfg.get("final_context_count", cfg.final_context_count))
    reasoning_mode = str(run_cfg.get("reasoning_mode", "auto"))

    embedder = get_embedding_provider(cfg)
    llm_mgr = get_model_manager(cfg)
    caps = get_evaluation_capabilities(cfg)

    case_results: list[dict[str, Any]] = []
    latencies: list[float] = []

    for idx, item in enumerate(items, start=1):
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        category = str(item.get("category") or "simple_factual")
        expected_docs = list(item.get("expected_documents") or [])
        expected_facts = list(item.get("expected_facts") or [])
        reference_answer = item.get("reference_answer")
        expected_unanswerable = bool(item.get("expected_unanswerable", False))

        t0 = time.perf_counter()
        all_accessible, _ = list_accessible_workspace_documents(
            db,
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            indexed_only=False,
        )
        indexed_docs = [d for d in all_accessible if d.status == "INDEXED"]
        plan = build_multi_doc_plan(
            question,
            indexed_docs,
            mode=reasoning_mode,
            all_accessible_docs=all_accessible,
        )
        use_multi = plan.is_multi_doc and len(indexed_docs) >= 2

        t_ret0 = time.perf_counter()
        if use_multi:
            md_res = run_multi_doc_retrieval(
                db,
                query=question,
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                plan=plan,
                accessible_docs=indexed_docs,
                rerank_enabled=rerank_enabled,
                max_total_chunks=max(final_context_count, 6),
                max_per_doc=3,
                settings=cfg,
            )
            selected = md_res.selected_context
            num_ctx = md_res.recommended_num_ctx
        else:
            md_res = None
            ret = run_hybrid_retrieval(
                db,
                query=question,
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                config=RetrievalConfig(
                    dense_top_k=dense_top_k,
                    bm25_top_k=bm25_top_k,
                    rerank_enabled=rerank_enabled,
                    final_context_count=final_context_count,
                ),
                settings=cfg,
            )
            selected = ret.selected_context
            num_ctx = cfg.llm_context_size
        retrieval_ms = round((time.perf_counter() - t_ret0) * 1000, 1)

        # Generate answer
        t_gen0 = time.perf_counter()
        if not selected:
            raw_answer = ABSTENTION_FALLBACK
            llm_ms = 0.0
        else:
            if use_multi and md_res is not None:
                sys_p, usr_p = build_multi_doc_prompt(
                    question=question,
                    evidence=selected,
                    multi_doc_result=md_res,
                )
            else:
                sys_p, usr_p = build_grounded_prompt(question=question, evidence=selected)
            gen = llm_mgr.generate_text(
                system_prompt=sys_p,
                user_prompt=usr_p,
                num_ctx=num_ctx,
                temperature=0.1,
                max_tokens=450,
                think=False,
            )
            raw_answer = gen["text"]
            llm_ms = round((time.perf_counter() - t_gen0) * 1000, 1)

        val = validate_and_build_citations(raw_answer, selected, query=question)
        retrieved_docs = [c.document_name for c in selected]
        retrieved_chunk_ids = [c.chunk_id for c in selected]
        evidence_text = "\n\n".join(c.extracted_text for c in selected)

        # Deterministic retrieval & grounding metrics
        ctx_recall = compute_recall_at_k(retrieved_docs, expected_docs) if not expected_unanswerable else None
        ctx_precision = compute_context_precision(retrieved_docs, expected_docs) if not expected_unanswerable else None
        mrr = compute_mrr(retrieved_docs, expected_docs) if not expected_unanswerable else None
        ndcg = compute_ndcg_at_k(retrieved_docs, expected_docs) if not expected_unanswerable else None
        cite_valid = compute_citation_validity_rate(
            val.citations,
            retrieved_chunk_ids,
            val.invalid_citation_ids,
        )
        fact_recall = compute_key_fact_recall(val.cleaned_answer, expected_facts) if not expected_unanswerable else None
        abstention_ok = compute_abstention_correct(expected_unanswerable, val.abstained)

        # Response relevancy via local nomic-embed-text cosine similarity
        response_relevancy: float | None = None
        if not expected_unanswerable and not val.abstained and val.cleaned_answer:
            try:
                q_vec = embedder.embed_query(question)
                a_vec = embedder.embed_query(val.cleaned_answer[:1000])
                response_relevancy = cosine_similarity(q_vec, a_vec)
            except Exception as exc:
                logger.warning("Relevancy embedding failed on case %d: %s", idx, exc)

        # Local LLM-as-judge for faithfulness & factual correctness
        faithfulness: float | None = None
        factual_correctness: float | None = None
        judge_rationale: str | None = None
        if use_llm_judge and not expected_unanswerable and selected and not val.abstained:
            j = _judge_faithfulness_and_correctness(
                question=question,
                answer=val.cleaned_answer,
                evidence_text=evidence_text,
                reference_answer=reference_answer,
                settings=cfg,
            )
            faithfulness = j["faithfulness"]
            factual_correctness = j["factual_correctness"]
            judge_rationale = j["rationale"]
        elif expected_unanswerable:
            faithfulness = 1.0 if val.abstained else 0.0
            factual_correctness = abstention_ok
            judge_rationale = (
                "Correctly abstained on unanswerable question."
                if val.abstained
                else "Failed to abstain on unanswerable question."
            )
        elif not use_llm_judge:
            factual_correctness = fact_recall

        # Case pass/fail rule (strictly honest!)
        if expected_unanswerable:
            passed = val.abstained
        else:
            recall_ok = ctx_recall is None or ctx_recall >= 0.5
            fact_ok = fact_recall is None or fact_recall >= 0.5
            faith_ok = faithfulness is None or faithfulness >= 0.5
            passed = (not val.abstained) and recall_ok and fact_ok and faith_ok

        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        latencies.append(total_ms)

        case_results.append(
            {
                "case_index": idx,
                "category": category,
                "question": question,
                "expected_unanswerable": expected_unanswerable,
                "expected_documents": expected_docs,
                "retrieved_documents": list(dict.fromkeys(retrieved_docs)),
                "expected_facts": expected_facts,
                "answer_preview": val.cleaned_answer[:400],
                "abstained": val.abstained,
                "citation_count": len(val.citations),
                "invalid_citation_ids": val.invalid_citation_ids,
                "passed": passed,
                "metrics": {
                    "faithfulness": faithfulness,
                    "context_precision": ctx_precision,
                    "context_recall": ctx_recall,
                    "response_relevancy": response_relevancy,
                    "factual_correctness": factual_correctness,
                    "fact_recall": fact_recall,
                    "mrr": mrr,
                    "ndcg_at_k": ndcg,
                    "citation_validity": cite_valid,
                    "abstention_correct": abstention_ok,
                },
                "judge_rationale": judge_rationale,
                "timings_ms": {
                    "retrieval_ms": retrieval_ms,
                    "llm_ms": llm_ms,
                    "total_ms": total_ms,
                },
            }
        )

    total_cases = len(case_results)
    passed_cases = sum(1 for c in case_results if c["passed"])
    unans_cases = [c for c in case_results if c["expected_unanswerable"]]

    summary_metrics = {
        "evaluator_engine": caps["evaluator_engine"],
        "ragas_installed": caps["ragas_installed"],
        "llm_judge_model": cfg.llm_model if use_llm_judge else None,
        "embedding_model": cfg.embedding_model,
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": total_cases - passed_cases,
        "pass_rate": round(passed_cases / total_cases, 4) if total_cases else 0.0,
        "faithfulness": _mean([c["metrics"]["faithfulness"] for c in case_results]),
        "context_precision": _mean([c["metrics"]["context_precision"] for c in case_results]),
        "context_recall": _mean([c["metrics"]["context_recall"] for c in case_results]),
        "response_relevancy": _mean([c["metrics"]["response_relevancy"] for c in case_results]),
        "factual_correctness": _mean([c["metrics"]["factual_correctness"] for c in case_results]),
        "fact_recall": _mean([c["metrics"]["fact_recall"] for c in case_results]),
        "mrr": _mean([c["metrics"]["mrr"] for c in case_results]),
        "ndcg_at_k": _mean([c["metrics"]["ndcg_at_k"] for c in case_results]),
        "citation_validity": _mean([c["metrics"]["citation_validity"] for c in case_results]),
        "abstention_accuracy": _mean([c["metrics"]["abstention_correct"] for c in unans_cases]),
    }
    avg_latency_ms = round(sum(latencies) / len(latencies), 1) if latencies else 0.0

    return {
        "metrics": summary_metrics,
        "case_results": case_results,
        "avg_latency_ms": avg_latency_ms,
        "capabilities": caps,
    }
