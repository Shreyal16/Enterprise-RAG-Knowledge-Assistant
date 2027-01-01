"""Automated offline & zero-cloud verification procedure for Enterprise AI Knowledge Assistant.

Verifies:
1. Zero cloud AI API endpoints / API keys in backend and frontend source/dist
2. Zero external CDN, remote font, or analytics/telemetry URLs in frontend source/html/dist
3. Zero dangerous XSS / execution primitives in production frontend code
4. Zero unsafe shell/pickle/YAML/SQL-interpolation primitives in backend code
5. All persistent storage, models, and caches resolve to D: drive
6. Local AI model assets exist on D: drive
7. Local services (PostgreSQL, Qdrant, Memurai, Ollama, FastAPI) respond healthy on 127.0.0.1
8. Real offline local inference smoke test (nomic-embed-text + CrossEncoder + qwen3-4b-q3)
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

CLOUD_PATTERNS = re.compile(
    r"api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis\.com|"
    r"cohere\.ai|api\.mistral\.ai|OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|"
    r"fonts\.googleapis\.com|fonts\.gstatic\.com|cdn\.jsdelivr\.net|unpkg\.com|"
    r"cdnjs\.cloudflare\.com|sentry\.io|posthog\.com|googletagmanager\.com|mixpanel\.com",
    re.IGNORECASE,
)

UNSAFE_FRONTEND = re.compile(
    r"(?<!ZERO\s)dangerouslySetInnerHTML|\.innerHTML\s*=|\beval\s*\(|new\s+Function\s*\("
)

UNSAFE_BACKEND = re.compile(
    r"shell\s*=\s*True|pickle\.load\s*\(|yaml\.load\s*\(|text\(\s*f[\"']"
)


def _scan_files(files: list[Path], pattern: re.Pattern[str]) -> list[str]:
    hits: list[str] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                hits.append(f"{f.relative_to(REPO_ROOT)}:{lineno}: {line.strip()[:120]}")
    return hits


def run_checks(*, skip_live_inference: bool = False) -> dict:
    results: dict[str, dict] = {}
    all_ok = True

    def record(name: str, ok: bool, detail: str | list[str]) -> None:
        nonlocal all_ok
        if not ok:
            all_ok = False
        results[name] = {"ok": ok, "detail": detail}
        badge = "PASS" if ok else "FAIL"
        print(f"[{badge}] {name}: {detail if isinstance(detail, str) else f'{len(detail)} issue(s)'}")
        if not ok and isinstance(detail, list):
            for h in detail[:10]:
                print(f"       -> {h}")

    # 1. Static source & bundle scan
    py_files = [
        p for p in (REPO_ROOT / "server" / "app").rglob("*.py")
        if "\\tests\\" not in str(p) and "/tests/" not in str(p)
    ]
    fe_src = [
        p for p in (REPO_ROOT / "client" / "src").rglob("*")
        if p.suffix in {".js", ".jsx", ".css"} and ".test." not in p.name
    ]
    fe_html = [REPO_ROOT / "client" / "index.html"] if (REPO_ROOT / "client" / "index.html").exists() else []
    dist_dir = REPO_ROOT / "client" / "dist"
    fe_dist = [
        p for p in dist_dir.rglob("*")
        if p.is_file() and p.suffix in {".html", ".css", ".js"}
    ] if dist_dir.exists() else []

    cloud_hits = _scan_files(py_files + fe_src + fe_html + fe_dist, CLOUD_PATTERNS)
    record("zero_cloud_ai_and_cdns", len(cloud_hits) == 0, f"Scanned {len(py_files) + len(fe_src) + len(fe_html) + len(fe_dist)} files (0 hits)" if not cloud_hits else cloud_hits)

    xss_hits = _scan_files(fe_src, UNSAFE_FRONTEND)
    record("frontend_xss_guard", len(xss_hits) == 0, f"Scanned {len(fe_src)} files (0 hits)" if not xss_hits else xss_hits)

    be_hits = _scan_files(py_files, UNSAFE_BACKEND)
    record("backend_unsafe_patterns", len(be_hits) == 0, f"Scanned {len(py_files)} files (0 hits)" if not be_hits else be_hits)

    # 2. Storage paths on D: drive
    from app.core.config import get_settings
    from app.core.storage_diagnostic import run_storage_diagnostic

    cfg = get_settings()
    diag = run_storage_diagnostic(cfg, strict=False)
    import shutil

    d_free_gib = round(shutil.disk_usage("D:\\").free / (1024**3), 2)
    record(
        "storage_on_d_drive",
        bool(diag["all_paths_on_required_drive"]),
        f"all_on_D={diag['all_paths_on_required_drive']}, warnings={diag['warning_count']}, D_free={d_free_gib} GiB",
    )

    # 3. Local model assets present on D:
    assets = {
        "qwen3_gguf": Path(cfg.llm_gguf_dir),
        "ollama_models": Path(cfg.ollama_models),
        "reranker_cache": Path(cfg.reranker_cache_dir),
        "hf_cache": Path(cfg.huggingface_hub_cache),
    }
    missing_assets = [k for k, p in assets.items() if not p.exists() or not any(p.iterdir())]
    record(
        "local_model_assets_present",
        len(missing_assets) == 0,
        f"Verified {len(assets)} model/cache dirs on D:" if not missing_assets else f"Missing: {missing_assets}",
    )

    # 4. Local services health (PG, Qdrant, Memurai, Ollama, FastAPI)
    import httpx
    from app.core.database import check_postgres_health
    from app.core.redis_client import check_redis_health

    pg_ok, pg_err = check_postgres_health()
    record("service_postgres_16", pg_ok, "ok (127.0.0.1:5432)" if pg_ok else str(pg_err))

    rd_ok, rd_err = check_redis_health()
    record("service_memurai_redis", rd_ok, "ok (127.0.0.1:6379)" if rd_ok else str(rd_err))

    try:
        qd = httpx.get(f"http://{cfg.qdrant_host}:{cfg.qdrant_port}/healthz", timeout=3.0)
        record("service_qdrant", qd.status_code == 200, f"HTTP {qd.status_code} (127.0.0.1:{cfg.qdrant_port})")
    except Exception as exc:
        record("service_qdrant", False, str(exc))

    try:
        ol = httpx.get(f"{cfg.ollama_base_url.rstrip('/')}/api/tags", timeout=3.0)
        names = [m.get("name", "") for m in ol.json().get("models", [])]
        has_llm = any(n.startswith(cfg.llm_model) for n in names)
        has_emb = any(n.startswith(cfg.embedding_model) for n in names)
        record(
            "service_ollama_models",
            ol.status_code == 200 and has_llm and has_emb,
            f"installed={names}",
        )
    except Exception as exc:
        record("service_ollama_models", False, str(exc))

    try:
        api_r = httpx.get(f"http://{cfg.api_host}:{cfg.api_port}/api/health/summary", timeout=5.0)
        has_sec_hdrs = (
            api_r.headers.get("X-Content-Type-Options") == "nosniff"
            and api_r.headers.get("X-Frame-Options") == "DENY"
        )
        record(
            "service_fastapi_and_security_headers",
            api_r.status_code == 200 and api_r.json().get("status") == "ok" and has_sec_hdrs,
            f"HTTP {api_r.status_code}, status={api_r.json().get('status')}, security_headers={has_sec_hdrs}",
        )
    except Exception as exc:
        record("service_fastapi_and_security_headers", False, str(exc))

    # 5. Live offline inference smoke (zero external calls!)
    if not skip_live_inference:
        from app.rag.embeddings.provider import get_embedding_provider
        from app.rag.generation.ollama_manager import get_model_manager
        from app.rag.reranking.cross_encoder import get_reranker
        from app.rag.retrieval.types import RetrievedCandidate

        try:
            vec = get_embedding_provider(cfg).embed_query("offline verification test")
            record("offline_embedding_inference", len(vec) == cfg.embedding_dimensions, f"dim={len(vec)}")
        except Exception as exc:
            record("offline_embedding_inference", False, str(exc))

        try:
            cands = [
                RetrievedCandidate(
                    chunk_id="c1", document_id="d1", document_name="doc.md",
                    page_number=1, page_end=1, section_heading=None, chunk_type="text",
                    extracted_text="Annual vacation leave is 20 days.", content_hash="h1",
                    visibility="workspace", owner_id=None,
                ),
                RetrievedCandidate(
                    chunk_id="c2", document_id="d2", document_name="other.md",
                    page_number=1, page_end=1, section_heading=None, chunk_type="text",
                    extracted_text="Office parking badge costs $10.", content_hash="h2",
                    visibility="workspace", owner_id=None,
                ),
            ]
            rr = get_reranker(cfg).rerank("How many vacation days?", cands, top_n=2, min_score=-20.0)
            record(
                "offline_crossencoder_rerank",
                len(rr.candidates) == 2 and rr.candidates[0].chunk_id == "c1",
                f"device={rr.device_used}, top={rr.candidates[0].chunk_id}, score={round(rr.candidates[0].rerank_score or 0, 3)}",
            )
        except Exception as exc:
            record("offline_crossencoder_rerank", False, str(exc))

        try:
            gen = get_model_manager(cfg).generate_text(
                system_prompt="Reply with exactly one word: OFFLINE_OK",
                user_prompt="Verify local inference.",
                max_tokens=16,
                think=False,
            )
            record(
                "offline_qwen3_inference",
                bool(gen.get("text")),
                f"model={gen['model']}, tok/s={gen['eval_tok_per_s']}, split={gen['allocation']['gpu_pct'] if gen.get('allocation') else '?'}% GPU, reply={gen['text']!r}",
            )
        except Exception as exc:
            record("offline_qwen3_inference", False, str(exc))

    summary = {"all_passed": all_ok, "checks": results}
    print(f"\nOVERALL: {'ALL CHECKS PASSED' if all_ok else 'ONE OR MORE CHECKS FAILED'}")
    return summary


if __name__ == "__main__":
    skip = "--no-inference" in sys.argv
    out = run_checks(skip_live_inference=skip)
    if "--json" in sys.argv:
        print(json.dumps(out, indent=2))
    sys.exit(0 if out["all_passed"] else 1)
