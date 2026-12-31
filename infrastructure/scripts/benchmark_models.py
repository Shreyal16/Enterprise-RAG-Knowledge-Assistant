#!/usr/bin/env python3
"""Real Hardware & Local AI Benchmark Utility (Phase 1).

Measures actual runtime behavior on the development machine — NEVER fabricates numbers.
Records:
- Storage diagnostic (verifying D: drive mandate)
- GPU baseline via nvidia-smi (total/used/free VRAM, util, temp)
- Ollama connectivity & installed models
- Exact qwen3-4b-q3 quantization verification (ollama show + GGUF header if present)
- Load time, VRAM before/after, actual GPU/CPU processor split (ollama ps)
- Prompt eval tok/s, generation tok/s, and total latency across context windows
- nomic-embed-text batch embedding latency, dimension check, and VRAM delta
- CrossEncoder reranking latency & device (CUDA vs logged CPU fallback)
- Sequential execution cycle: embed -> unload -> rerank -> release -> LLM generate

Outputs JSON to D:\\rag\\storage\\exports\\benchmark_<timestamp>.json
Optionally updates D:\\rag\\BENCHMARKS.md with --write-markdown.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(SCRIPT_DIR))

import storage_diagnostic  # noqa: E402
import verify_gguf_quant  # noqa: E402

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b-q3")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text")
RERANKER_MODEL = os.environ.get("RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
GGUF_PATH = Path(os.environ.get("LLM_GGUF_DIR", "D:/rag/storage/models/llm")) / "Qwen3-4B-Q3_K_M.gguf"
EXPORTS_DIR = Path(os.environ.get("EXPORTS_DIR", "D:/rag/storage/exports"))
BENCHMARKS_MD = REPO_ROOT / "BENCHMARKS.md"

BENCH_PROMPT = (
    "You are an enterprise policy assistant. In exactly 4 concise bullet points, "
    "explain why hybrid retrieval combining dense vectors and BM25 improves accuracy "
    "for policy handbooks containing dates, IDs, and technical acronyms."
)

SAMPLE_DOCS = [
    "search_document: Employees accrue 20 days of annual paid leave in 2026, increasing to 24 days after 5 years of tenure.",
    "search_document: Travel meal reimbursement is capped at $75 per day domestically with itemized receipts required.",
    "search_document: Remote work equipment stipend is $1,200 every 36 months for full-time engineering staff.",
    "search_document: Incident severity SEV-1 requires on-call acknowledgement within 15 minutes and executive update within 1 hour.",
    "search_document: Password rotation requires 16-character passphrases with mandatory hardware MFA tokens.",
    "search_document: Quarterly security audits cover RBAC permissions, workspace isolation, and encryption at rest.",
    "search_document: Parental leave policy provides 16 weeks of fully paid leave for primary and secondary caregivers.",
    "search_document: Procurement purchases over $10,000 require written approval from Finance and Department VP.",
]


def _run_cmd(args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except Exception as exc:
        return 1, "", str(exc)


def query_nvidia_smi() -> dict[str, Any]:
    rc, out, err = _run_cmd(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    if rc != 0 or not out:
        return {"available": False, "error": err or f"exit={rc}"}
    line = out.splitlines()[0]
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 7:
        return {"available": False, "raw": out}
    return {
        "available": True,
        "name": parts[0],
        "memory_total_mib": int(parts[1]),
        "memory_used_mib": int(parts[2]),
        "memory_free_mib": int(parts[3]),
        "utilization_gpu_pct": int(parts[4]),
        "temperature_c": int(parts[5]),
        "driver_version": parts[6],
    }


def _http_json(method: str, path: str, payload: dict | None = None, timeout: int = 180) -> dict[str, Any]:
    url = f"{OLLAMA_BASE_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def query_ollama_ps() -> dict[str, Any]:
    rc, out, err = _run_cmd(["ollama", "ps"])
    result: dict[str, Any] = {"cli_rc": rc, "raw_table": out if rc == 0 else err, "models": []}
    try:
        api = _http_json("GET", "/api/ps", timeout=5)
        for m in api.get("models", []):
            size = m.get("size", 0) or 0
            size_vram = m.get("size_vram", 0) or 0
            gpu_pct = round((size_vram / size) * 100, 1) if size > 0 else 0.0
            cpu_pct = round(100.0 - gpu_pct, 1) if size > 0 else 0.0
            result["models"].append(
                {
                    "name": m.get("name"),
                    "size_mib": round(size / (1024**2), 1),
                    "size_vram_mib": round(size_vram / (1024**2), 1),
                    "gpu_pct": gpu_pct,
                    "cpu_pct": cpu_pct,
                    "partial_cpu_offload": 0 < gpu_pct < 99.5,
                    "cpu_only": gpu_pct == 0.0 and size > 0,
                    "context_length": m.get("context_length"),
                    "quantization_level": (m.get("details") or {}).get("quantization_level"),
                }
            )
    except Exception as exc:
        result["api_error"] = str(exc)
    return result


def unload_ollama_model(model: str) -> None:
    try:
        _http_json("POST", "/api/generate", {"model": model, "prompt": "", "keep_alive": 0}, timeout=30)
        time.sleep(1.5)
    except Exception:
        pass


def check_ollama_status() -> dict[str, Any]:
    status: dict[str, Any] = {"base_url": OLLAMA_BASE_URL, "reachable": False, "models": []}
    try:
        tags = _http_json("GET", "/api/tags", timeout=5)
        status["reachable"] = True
        status["models"] = [
            {
                "name": m.get("name"),
                "size_gib": round((m.get("size", 0) or 0) / (1024**3), 3),
                "quantization_level": (m.get("details") or {}).get("quantization_level"),
                "parameter_size": (m.get("details") or {}).get("parameter_size"),
                "family": (m.get("details") or {}).get("family"),
            }
            for m in tags.get("models", [])
        ]
    except Exception as exc:
        status["error"] = str(exc)
    return status


def benchmark_llm(ctx_sizes: list[int]) -> list[dict[str, Any]]:
    results = []
    for num_ctx in ctx_sizes:
        unload_ollama_model(LLM_MODEL)
        vram_before = query_nvidia_smi()
        t0 = time.perf_counter()
        try:
            resp = _http_json(
                "POST",
                "/api/generate",
                {
                    "model": LLM_MODEL,
                    "prompt": BENCH_PROMPT,
                    "stream": False,
                    "think": False,
                    "keep_alive": "2m",
                    "options": {
                        "num_ctx": num_ctx,
                        "temperature": 0.2,
                        "num_predict": 160,
                    },
                },
                timeout=240,
            )
            total_s = time.perf_counter() - t0
            vram_after = query_nvidia_smi()
            ps = query_ollama_ps()
            load_s = (resp.get("load_duration", 0) or 0) / 1e9
            prompt_tokens = resp.get("prompt_eval_count", 0) or 0
            prompt_s = (resp.get("prompt_eval_duration", 0) or 0) / 1e9
            eval_tokens = resp.get("eval_count", 0) or 0
            eval_s = (resp.get("eval_duration", 0) or 0) / 1e9
            results.append(
                {
                    "model": LLM_MODEL,
                    "num_ctx": num_ctx,
                    "status": "ok",
                    "load_time_s": round(load_s, 3),
                    "total_latency_s": round(total_s, 3),
                    "prompt_tokens": prompt_tokens,
                    "prompt_tok_per_s": round(prompt_tokens / prompt_s, 2) if prompt_s > 0 else None,
                    "eval_tokens": eval_tokens,
                    "eval_tok_per_s": round(eval_tokens / eval_s, 2) if eval_s > 0 else None,
                    "vram_before_mib": vram_before.get("memory_used_mib"),
                    "vram_after_mib": vram_after.get("memory_used_mib"),
                    "gpu_util_pct": vram_after.get("utilization_gpu_pct"),
                    "gpu_temp_c": vram_after.get("temperature_c"),
                    "processor_split": ps.get("models", []),
                    "ollama_ps_raw": ps.get("raw_table"),
                }
            )
        except Exception as exc:
            results.append(
                {
                    "model": LLM_MODEL,
                    "num_ctx": num_ctx,
                    "status": "error",
                    "error": str(exc),
                    "vram_before_mib": vram_before.get("memory_used_mib"),
                }
            )
    unload_ollama_model(LLM_MODEL)
    return results


def benchmark_embeddings() -> dict[str, Any]:
    unload_ollama_model(LLM_MODEL)
    vram_before = query_nvidia_smi()
    t0 = time.perf_counter()
    try:
        resp = _http_json(
            "POST",
            "/api/embed",
            {
                "model": EMBEDDING_MODEL,
                "input": SAMPLE_DOCS,
                "keep_alive": 0,
            },
            timeout=120,
        )
        elapsed_s = time.perf_counter() - t0
        vram_after = query_nvidia_smi()
        embeddings = resp.get("embeddings", [])
        dim = len(embeddings[0]) if embeddings else 0
        return {
            "model": EMBEDDING_MODEL,
            "status": "ok",
            "batch_size": len(SAMPLE_DOCS),
            "dimensions": dim,
            "elapsed_s": round(elapsed_s, 3),
            "docs_per_s": round(len(SAMPLE_DOCS) / elapsed_s, 2) if elapsed_s > 0 else None,
            "vram_before_mib": vram_before.get("memory_used_mib"),
            "vram_after_mib": vram_after.get("memory_used_mib"),
        }
    except Exception as exc:
        return {"model": EMBEDDING_MODEL, "status": "error", "error": str(exc)}


def benchmark_reranker() -> dict[str, Any]:
    cache_dir = os.environ.get("RERANKER_CACHE_DIR", "D:/rag/storage/models/reranker")
    try:
        import torch
        from sentence_transformers import CrossEncoder
    except ImportError as exc:
        return {"model": RERANKER_MODEL, "status": "skipped", "reason": f"Missing package: {exc}"}

    device = "cuda" if torch.cuda.is_available() else "cpu"
    vram_before = query_nvidia_smi()
    pairs = [("What is the annual leave policy in 2026?", doc) for doc in SAMPLE_DOCS]
    try:
        t0 = time.perf_counter()
        model = CrossEncoder(RERANKER_MODEL, device=device, cache_folder=cache_dir)
        load_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        scores = model.predict(pairs)
        infer_s = time.perf_counter() - t1
        vram_after = query_nvidia_smi()
        top_idx = int(max(range(len(scores)), key=lambda i: float(scores[i])))
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
        return {
            "model": RERANKER_MODEL,
            "status": "ok",
            "device_used": device,
            "cuda_available": torch.cuda.is_available(),
            "load_time_s": round(load_s, 3),
            "rerank_time_s": round(infer_s, 3),
            "pair_count": len(pairs),
            "top_doc_index": top_idx,
            "top_score": round(float(scores[top_idx]), 4),
            "vram_before_mib": vram_before.get("memory_used_mib"),
            "vram_after_mib": vram_after.get("memory_used_mib"),
        }
    except Exception as exc:
        return {"model": RERANKER_MODEL, "status": "error", "device_attempted": device, "error": str(exc)}


def dir_size_gib(path: Path) -> float | None:
    if not path.exists():
        return None
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
        return round(total / (1024**3), 3)
    except Exception:
        return None


def inspect_ollama_show(model: str) -> dict[str, Any]:
    try:
        resp = _http_json("POST", "/api/show", {"model": model}, timeout=15)
        return {
            "details": resp.get("details"),
            "parameters": resp.get("parameters"),
            "capabilities": resp.get("capabilities"),
        }
    except Exception as exc:
        return {"error": str(exc)}


def benchmark_sequential_cycle(num_ctx: int = 2048) -> dict[str, Any]:
    """Run one realistic sequential RAG inference cycle without stacking models in VRAM:
    1) Embed query (nomic-embed-text, keep_alive=0)
    2) Rerank 8 passages (CrossEncoder, CUDA if available else logged CPU) + release
    3) Generate answer (qwen3-4b-q3, num_ctx=2048) + record ollama ps split
    """
    cache_dir = os.environ.get("RERANKER_CACHE_DIR", "D:/rag/storage/models/reranker")
    query = "What is the annual leave policy in 2026?"
    cycle: dict[str, Any] = {"status": "ok", "num_ctx": num_ctx, "stages": {}}
    t_cycle = time.perf_counter()

    # Stage 1: Embed query
    unload_ollama_model(LLM_MODEL)
    vram_s1_before = query_nvidia_smi()
    t0 = time.perf_counter()
    try:
        emb_resp = _http_json(
            "POST",
            "/api/embed",
            {"model": EMBEDDING_MODEL, "input": [f"search_query: {query}"], "keep_alive": 0},
            timeout=120,
        )
        t_s1 = time.perf_counter() - t0
        emb_vecs = emb_resp.get("embeddings", [])
        cycle["stages"]["embedding"] = {
            "status": "ok",
            "elapsed_s": round(t_s1, 3),
            "dimensions": len(emb_vecs[0]) if emb_vecs else 0,
            "vram_before_mib": vram_s1_before.get("memory_used_mib"),
            "vram_after_mib": query_nvidia_smi().get("memory_used_mib"),
        }
    except Exception as exc:
        cycle["status"] = "error"
        cycle["stages"]["embedding"] = {"status": "error", "error": str(exc)}
        return cycle

    # Stage 2: Rerank
    vram_s2_before = query_nvidia_smi()
    try:
        import torch
        from sentence_transformers import CrossEncoder

        device = "cuda" if torch.cuda.is_available() else "cpu"
        t0 = time.perf_counter()
        rr = CrossEncoder(RERANKER_MODEL, device=device, cache_folder=cache_dir)
        load_s = time.perf_counter() - t0
        pairs = [(query, d) for d in SAMPLE_DOCS]
        t1 = time.perf_counter()
        scores = rr.predict(pairs)
        infer_s = time.perf_counter() - t1
        order = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)
        top_docs = [SAMPLE_DOCS[i] for i in order[:3]]
        del rr
        if device == "cuda":
            torch.cuda.empty_cache()
        cycle["stages"]["reranking"] = {
            "status": "ok",
            "device_used": device,
            "load_time_s": round(load_s, 3),
            "infer_time_s": round(infer_s, 3),
            "top_score": round(float(scores[order[0]]), 4),
            "vram_before_mib": vram_s2_before.get("memory_used_mib"),
            "vram_after_release_mib": query_nvidia_smi().get("memory_used_mib"),
        }
    except Exception as exc:
        cycle["status"] = "error"
        cycle["stages"]["reranking"] = {"status": "error", "error": str(exc)}
        return cycle

    # Stage 3: Grounded LLM generation
    vram_s3_before = query_nvidia_smi()
    context = "\n".join(f"[C{i+1}] {d}" for i, d in enumerate(top_docs))
    prompt = (
        "Answer ONLY from the evidence below and cite [C#].\n\n"
        f"{context}\n\nQuestion: {query}\nAnswer:"
    )
    t0 = time.perf_counter()
    try:
        gen = _http_json(
            "POST",
            "/api/generate",
            {
                "model": LLM_MODEL,
                "prompt": prompt,
                "stream": False,
                "think": False,
                "keep_alive": "2m",
                "options": {"num_ctx": num_ctx, "temperature": 0.2, "num_predict": 120},
            },
            timeout=240,
        )
        t_s3 = time.perf_counter() - t0
        eval_tokens = gen.get("eval_count", 0) or 0
        eval_s = (gen.get("eval_duration", 0) or 0) / 1e9
        ps = query_ollama_ps()
        cycle["stages"]["generation"] = {
            "status": "ok",
            "elapsed_s": round(t_s3, 3),
            "load_time_s": round((gen.get("load_duration", 0) or 0) / 1e9, 3),
            "eval_tokens": eval_tokens,
            "eval_tok_per_s": round(eval_tokens / eval_s, 2) if eval_s > 0 else None,
            "vram_before_mib": vram_s3_before.get("memory_used_mib"),
            "vram_after_mib": query_nvidia_smi().get("memory_used_mib"),
            "processor_split": ps.get("models", []),
            "answer_preview": (gen.get("response") or "")[:300],
        }
    except Exception as exc:
        cycle["status"] = "error"
        cycle["stages"]["generation"] = {"status": "error", "error": str(exc)}
        return cycle

    cycle["total_cycle_s"] = round(time.perf_counter() - t_cycle, 3)
    unload_ollama_model(LLM_MODEL)
    return cycle


def render_markdown(report: dict[str, Any]) -> str:
    gpu = report["gpu_baseline"]
    ollama = report["ollama_status"]
    gguf = report.get("gguf_verification") or {}
    lines = [
        "# Benchmarks — Real Local Hardware Measurements",
        "",
        f"> Last run: `{report['timestamp_utc']}`",
        "> Policy: **Zero fabricated numbers.** Any component not yet installed or executed is explicitly marked `PENDING`.",
        "",
        "## Hardware & Environment Baseline",
        "",
        "| Metric | Measured Value |",
        "|---|---|",
        f"| GPU | `{gpu.get('name', 'N/A')}` |" if gpu.get("available") else f"| GPU | Unavailable ({gpu.get('error')}) |",
        f"| Total VRAM | `{gpu.get('memory_total_mib')} MiB` |" if gpu.get("available") else "| Total VRAM | N/A |",
        f"| Baseline Used / Free VRAM | `{gpu.get('memory_used_mib')} MiB` / `{gpu.get('memory_free_mib')} MiB` |" if gpu.get("available") else "| Baseline VRAM | N/A |",
        f"| Driver Version | `{gpu.get('driver_version')}` |" if gpu.get("available") else "| Driver | N/A |",
        f"| Ollama Reachable | `{ollama.get('reachable')}` (`{ollama.get('base_url')}`) |",
        f"| GGUF Quantization Verified | `{gguf.get('file_type_name', 'PENDING')}` (exact Q3_K_M: `{gguf.get('is_exact_q3_k_m', 'PENDING')}`) |",
        "",
        "## Storage Locations (D: Drive Check)",
        "",
        f"All resolved paths on `{report['storage_diagnostic']['required_drive']}`: **`{report['storage_diagnostic']['all_paths_on_required_drive']}`**",
        "",
        "| Key | Resolved Path | On D: | Exists |",
        "|---|---|---|---|",
    ]
    for p in report["storage_diagnostic"]["paths"]:
        if p["key"] in {"STORAGE_ROOT", "OLLAMA_MODELS", "LLM_GGUF_DIR", "RERANKER_CACHE_DIR", "HF_HOME", "DOCUMENTS_DIR", "EXPORTS_DIR", "LOGS_DIR"}:
            lines.append(f"| `{p['key']}` | `{p['resolved_path']}` | `{p['on_required_drive']}` | `{p['exists']}` |")

    lines.extend(["", "## Qwen3 4B Q3_K_M Context Window Benchmarks", ""])
    llm_runs = report.get("llm_benchmarks") or []
    if llm_runs:
        lines.append("| `num_ctx` | Status | Load (s) | Prompt tok/s | Gen tok/s | Total (s) | VRAM Before→After (MiB) | GPU/CPU Split | Temp (°C) |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for r in llm_runs:
            if r.get("status") == "ok":
                split_list = r.get("processor_split") or []
                split_str = f"{split_list[0]['gpu_pct']}% GPU / {split_list[0]['cpu_pct']}% CPU" if split_list else "unknown"
                if split_list and split_list[0].get("partial_cpu_offload"):
                    split_str += " (partial offload)"
                lines.append(
                    f"| `{r['num_ctx']}` | ok | {r['load_time_s']} | {r['prompt_tok_per_s']} | {r['eval_tok_per_s']} | {r['total_latency_s']} | {r['vram_before_mib']}→{r['vram_after_mib']} | {split_str} | {r['gpu_temp_c']} |"
                )
            else:
                lines.append(f"| `{r['num_ctx']}` | error | — | — | — | — | {r.get('vram_before_mib')}→— | {r.get('error')} | — |")
    else:
        lines.append("_PENDING — Install Ollama and register `qwen3-4b-q3`, then run `python infrastructure\\scripts\\benchmark_models.py --write-markdown`._")

    lines.extend(["", "## Embedding Benchmark (`nomic-embed-text`)", ""])
    emb = report.get("embedding_benchmark")
    if emb and emb.get("status") == "ok":
        lines.append(f"- Batch size: `{emb['batch_size']}` | Dimensions: `{emb['dimensions']}` | Latency: `{emb['elapsed_s']}s` (`{emb['docs_per_s']} docs/s`) | VRAM: `{emb['vram_before_mib']}→{emb['vram_after_mib']} MiB`")
    else:
        detail = emb.get("error") if emb else "Ollama model not yet installed/run"
        lines.append(f"_PENDING — {detail}_")

    lines.extend(["", "## Reranker Benchmark (`cross-encoder/ms-marco-MiniLM-L-6-v2`)", ""])
    rr = report.get("reranker_benchmark")
    if rr and rr.get("status") == "ok":
        lines.append(f"- Device used: `{rr['device_used']}` (CUDA available: `{rr['cuda_available']}`) | Load: `{rr['load_time_s']}s` | Rerank ({rr['pair_count']} pairs): `{rr['rerank_time_s']}s` | Top doc idx: `{rr['top_doc_index']}` (score `{rr['top_score']}`) | VRAM: `{rr['vram_before_mib']}→{rr['vram_after_mib']} MiB`")
    else:
        detail = (rr.get("reason") or rr.get("error")) if rr else "Dependencies/model not yet installed"
        lines.append(f"_PENDING — {detail}_")

    lines.extend(["", "## Sequential GPU Cycle (`embed → rerank → release → qwen3 generate`)", ""])
    seq = report.get("sequential_cycle")
    if seq and seq.get("status") == "ok":
        st = seq["stages"]
        gen_split = st["generation"].get("processor_split") or []
        split_str = f"{gen_split[0]['gpu_pct']}% GPU / {gen_split[0]['cpu_pct']}% CPU" if gen_split else "unknown"
        lines.extend([
            f"- **Total sequential cycle**: `{seq['total_cycle_s']}s` (`num_ctx={seq['num_ctx']}`)",
            f"  1. Embedding (`nomic-embed-text`, `keep_alive=0`): `{st['embedding']['elapsed_s']}s`, dim=`{st['embedding']['dimensions']}`, VRAM `{st['embedding']['vram_before_mib']}→{st['embedding']['vram_after_mib']} MiB`",
            f"  2. Reranking (`CrossEncoder`, device=`{st['reranking']['device_used']}`): load=`{st['reranking']['load_time_s']}s`, infer=`{st['reranking']['infer_time_s']}s`, VRAM `{st['reranking']['vram_before_mib']}→{st['reranking']['vram_after_release_mib']} MiB` (after release)",
            f"  3. Generation (`qwen3-4b-q3`): `{st['generation']['elapsed_s']}s` (load=`{st['generation']['load_time_s']}s`, `{st['generation']['eval_tok_per_s']} tok/s`), VRAM `{st['generation']['vram_before_mib']}→{st['generation']['vram_after_mib']} MiB`, split=`{split_str}`",
        ])
    else:
        lines.append(f"_PENDING — {seq.get('stages') if seq else 'Not yet executed'}_")

    audit = report.get("disk_location_audit") or {}
    if audit:
        lines.extend([
            "",
            "## C: vs D: Storage Audit",
            "",
            f"- `D:\\rag\\storage\\models\\ollama`: `{audit.get('d_ollama_models_gib')} GiB`",
            f"- `D:\\rag\\storage\\models\\llm`: `{audit.get('d_llm_gguf_gib')} GiB`",
            f"- `D:\\rag\\storage\\models\\reranker`: `{audit.get('d_reranker_gib')} GiB`",
            f"- `D:\\rag\\storage\\cache`: `{audit.get('d_cache_gib')} GiB`",
            f"- `C:\\Users\\<user>\\.ollama\\models` exists / size: `{audit.get('c_ollama_models_exists')}` / `{audit.get('c_ollama_models_gib')} GiB`",
        ])

    lines.extend([
        "",
        "## Recommended Runtime Settings",
        "",
        "To be finalized after live `qwen3-4b-q3` measurements complete. Provisional safe defaults for 4GB VRAM:",
        "- `LLM_CONTEXT_SIZE=2048`, `LLM_NUM_PARALLEL=1`, `LLM_KEEP_ALIVE=5m`",
        "- `EMBEDDING_KEEP_ALIVE=0` (release before LLM/reranker when VRAM is tight)",
        "- `RERANKER_UNLOAD_AFTER_USE=true` (GPU-first with logged CPU fallback if free VRAM < `600 MiB`)",
    ])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark local Ollama LLM, embeddings, and CrossEncoder.")
    parser.add_argument("--ctx", type=str, default="1024,2048,4096", help="Comma-separated context windows to test")
    parser.add_argument("--write-markdown", action="store_true", help="Write results to BENCHMARKS.md")
    args = parser.parse_args()

    ctx_sizes = [int(x.strip()) for x in args.ctx.split(",") if x.strip()]
    ts = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "timestamp_utc": ts.isoformat(),
        "storage_diagnostic": storage_diagnostic.collect_storage_diagnostic(strict=False),
        "gpu_baseline": query_nvidia_smi(),
        "ollama_status": check_ollama_status(),
        "gguf_verification": None,
        "ollama_show": None,
        "llm_benchmarks": [],
        "embedding_benchmark": None,
        "reranker_benchmark": None,
        "sequential_cycle": None,
        "disk_location_audit": {},
    }

    if GGUF_PATH.is_file():
        try:
            report["gguf_verification"] = verify_gguf_quant.inspect_gguf(GGUF_PATH)
        except Exception as exc:
            report["gguf_verification"] = {"error": str(exc)}

    if report["ollama_status"]["reachable"]:
        installed = {m["name"].split(":")[0] for m in report["ollama_status"]["models"]}
        installed_full = {m["name"] for m in report["ollama_status"]["models"]}
        has_llm = LLM_MODEL in installed_full or LLM_MODEL in installed
        has_emb = EMBEDDING_MODEL in installed_full or EMBEDDING_MODEL in installed
        if has_llm:
            report["ollama_show"] = inspect_ollama_show(LLM_MODEL)
            report["llm_benchmarks"] = benchmark_llm(ctx_sizes)
        if has_emb:
            report["embedding_benchmark"] = benchmark_embeddings()
    else:
        has_llm = False
        has_emb = False

    report["reranker_benchmark"] = benchmark_reranker()

    if has_llm and has_emb and report["reranker_benchmark"].get("status") == "ok":
        report["sequential_cycle"] = benchmark_sequential_cycle(num_ctx=2048)

    c_ollama = Path.home() / ".ollama" / "models"
    report["disk_location_audit"] = {
        "d_ollama_models_gib": dir_size_gib(Path("D:/rag/storage/models/ollama")),
        "d_llm_gguf_gib": dir_size_gib(Path("D:/rag/storage/models/llm")),
        "d_reranker_gib": dir_size_gib(Path("D:/rag/storage/models/reranker")),
        "d_cache_gib": dir_size_gib(Path("D:/rag/storage/cache")),
        "c_ollama_models_exists": c_ollama.exists(),
        "c_ollama_models_gib": dir_size_gib(c_ollama),
    }

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = EXPORTS_DIR / f"benchmark_{ts.strftime('%Y%m%dT%H%M%SZ')}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote raw benchmark JSON: {out_file}")

    if args.write_markdown:
        md = render_markdown(report)
        BENCHMARKS_MD.write_text(md, encoding="utf-8")
        print(f"Updated {BENCHMARKS_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
