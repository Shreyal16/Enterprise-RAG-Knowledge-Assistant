# Architecture — Enterprise AI Knowledge Assistant (Fully Local Advanced RAG)

## 1. Architectural Principles

1. **100% Local AI & Privacy**: LLM inference, embeddings, reranking, parsing, OCR, vector search, lexical search, and RAG evaluation execute exclusively on local hardware (`127.0.0.1`). Zero cloud AI SDKs, zero silent fallbacks, zero telemetry, zero remote fonts or CDNs.
2. **Windows-Native Local Development (No WSL2 / No Docker Desktop Required)**: All dev services run natively on Windows with binaries and persistent data stored strictly on `D:`. `docker-compose.yml` and future Dockerfiles remain **optional** deployment configurations for Linux/cloud self-hosting.
3. **Offline-First Operation**: Network access is used once during initial setup to download binaries, packages, and model weights. After setup, the application runs fully offline (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `DOCLING_ENABLE_REMOTE_SERVICES=false`).
4. **D: Drive Storage Mandate**: Because `C:` has limited free space (`~14.68 GiB` free), **all** databases, vector indexes, Redis/Memurai persistence, runtimes, model weights, caches, uploads, exports, and logs reside on `D:`.
5. **Hardware-Aware Sequential GPU Execution**: Tailored for `Intel i5-12450H` / `RTX 3050 Laptop GPU (4GB VRAM)` / `16GB RAM`. Serialize embedding, reranking, and LLM inference through a shared GPU lock; transparently log partial CPU offloading whenever VRAM constraints require it.
6. **Durable Consistency Over Caches**: PostgreSQL is the single source of truth for users, permissions, document chunks, BM25 tokens, and `workspace_index_state.index_generation`. Memurai/Redis accelerates invalidation and caching, never correctness.

---

## 2. Deployment & Runtime Topology (Windows-Native Dev)

| Component | Windows-Native Dev Runtime | Persistent Data / Binary Path (All on `D:`) | Linux / Cloud Prod Alternative |
|---|---|---|---|
| `PostgreSQL 16` | Portable EDB Windows ZIP binaries (`pg_ctl`, no admin needed) | Binary: `D:\rag\runtime\postgres` \| Data: **`D:\rag\data\postgres`** | `postgres:16-alpine` container (`docker-compose.yml`) |
| `Qdrant` | Official standalone Windows binary (`qdrant.exe`, HTTP `6333` / gRPC `6334`, telemetry disabled) | Binary: `D:\rag\runtime\qdrant` \| Data: **`D:\rag\data\qdrant`** | `qdrant/qdrant` container (`docker-compose.yml`) |
| `Redis-compatible Broker` | **Memurai Developer Edition** (native Windows, RESP wire-compatible, port `6379`) | Persistence: **`D:\rag\data\redis`** *(see constraint note below)* | `redis:7-alpine` container (`docker-compose.yml`) |
| `Celery 5.4 Worker` | Native Windows (`D:\rag\.venv`), **`--pool=solo --concurrency=1`** | Logs: `D:\rag\storage\logs\worker.log` | Linux `prefork` worker for CPU/I/O queues + dedicated `--concurrency=1` GPU queue |
| `Ollama` | Native Windows (`v0.40.26`, CUDA `8.6` / `cuda_v13`) | Binary: `D:\Ollama` \| Models: **`D:\rag\storage\models\ollama`** | Containerized Ollama w/ NVIDIA Container Toolkit or host systemd service |
| `FastAPI Backend` | Native Windows (`D:\rag\.venv`, Python `3.12.5`) | Uploads/Logs/Exports: `D:\rag\storage\{documents,logs,exports}` | Gunicorn + Uvicorn workers container |
| `React + Vite UI` | Native Windows Node.js (`v20.14.0`, port `5173`) | Bundled `pdfjs-dist` worker, zero CDN | Static build served by Nginx/Caddy |

> **Memurai Developer Edition Constraint (Documented Honestly)**:
> Free strictly for local development/testing. Auto-shuts down after **10 days of continuous uptime** (requires service restart), caps memory at **50% system RAM**, and **may not be used in production**. Production Linux deployments switch to official `redis:7-alpine` via `docker-compose.yml` with zero code changes (`REDIS_URL` / `CELERY_BROKER_URL`).
> **Verified Live Compatibility**: `Memurai Developer v4.1.2` + `Celery 5.7.0` + `kombu 5.7.0` + **`redis-py 6.4.0`** (`kombu 5.7.0` rejects `redis<6.1.0` with `VersionMismatch`) — verified live with `--pool=solo --concurrency=1` for dispatch, acknowledgement, retry recovery, failure recording, and graceful remote shutdown.

> **Why standalone `qdrant.exe` instead of `qdrant-client` local file mode**:
> Embedded local mode uses an exclusive file lock, preventing FastAPI and the Celery ingestion worker from accessing Qdrant concurrently. Running standalone `qdrant.exe` over `127.0.0.1:6333` gives full concurrent multi-process access with persistent storage on `D:\rag\data\qdrant`.

### Mandatory D: Drive Directory Layout

```text
D:\Ollama\                                # Native Windows Ollama v0.40.26 binaries
D:\rag\
├── .venv\                                # Python 3.12.5 venv (torch 2.6.0+cu124, backend deps)
├── runtime\                              # Native Windows service binaries (gitignored)
│   ├── postgres\                         # Portable EDB PostgreSQL 16 ZIP binaries
│   └── qdrant\                           # Standalone qdrant.exe
├── data\                                 # Persistent stateful service data (gitignored)
│   ├── postgres\                         # PostgreSQL cluster (initdb -D D:\rag\data\postgres)
│   ├── qdrant\                           # Qdrant collections, HNSW indexes & snapshots
│   └── redis\                            # Memurai AOF/RDB persistence directory
└── storage\                              # App files, models, caches & logs (gitignored)
    ├── documents\                        # Uploaded originals keyed by workspace_id/document_id/vN/
    ├── exports\                          # Benchmark JSON/CSV reports, evaluation exports
    ├── logs\                             # Structured JSON logs (app.log, worker.log, postgres.log, qdrant.log)
    ├── sample_docs\                      # Synthetic enterprise evaluation corpus (Phase 8)
    ├── tmp\                              # Transient ingestion scratch files
    ├── models\
    │   ├── ollama\                       # OLLAMA_MODELS (qwen3-4b-q3, nomic-embed-text)
    │   ├── llm\                          # Verified Qwen3-4B-Q3_K_M.gguf (1.933 GiB)
    │   ├── reranker\                     # Local CrossEncoder weights (0.086 GiB)
    │   ├── docling\                      # Local Docling layout/table artifacts
    │   └── rapidocr\                     # Local RapidOCR ONNX models
    └── cache\
        ├── huggingface\                  # HF_HOME & HUGGINGFACE_HUB_CACHE
        ├── sentence_transformers\        # SENTENCE_TRANSFORMERS_HOME
        ├── torch\                        # TORCH_HOME
        ├── pip\                          # PIP_CACHE_DIR
        └── npm\                          # NPM_CONFIG_CACHE
```

### Startup Storage Diagnostic

On startup of FastAPI, Celery, and CLI utilities (`infrastructure/scripts/storage_diagnostic.py`), the runtime resolves and logs:
- Every configured data (`D:\rag\data\*`), runtime (`D:\rag\runtime\*`), storage, model, cache, upload, export, and log directory.
- Exact Windows drive letter for each resolved path (`D:` check; warns or blocks in strict mode if any resolves to `C:`).
- `OLLAMA_MODELS` env var (process + User/Machine registry level).
- Free/used disk space on `D:` and `C:`.

---

## 3. Shared GPU Resource Manager & Sequential Execution Strategy

Measured baseline on **RTX 3050 Laptop GPU (`4096 MiB` total VRAM)** (see [BENCHMARKS.md](BENCHMARKS.md)):
- `num_ctx=1024`: **`100.0% GPU / 0.0% CPU`**, `57.56 tok/s`, `3635 MiB` VRAM
- `num_ctx=2048` *(default)*: **`83.3% GPU / 16.7% CPU` (partial offload)**, `47.81 tok/s`, `301.68 tok/s` prompt eval, `3476 MiB` VRAM
- `num_ctx=4096` *(multi-doc)*: **`75.9% GPU / 24.1% CPU` (partial offload)**, `36.80 tok/s`, `3666 MiB` VRAM
- Sequential cycle (`embed → rerank → release → qwen3 generate`, `num_ctx=2048`, offline): **`12.421s` total** (`CrossEncoder` CUDA released cleanly `1288→1288 MiB`).

### Policy
- Never stack embedding, reranking, and LLM models simultaneously in VRAM.
- Guard GPU stages via Redis/Memurai distributed lock (`rag:gpu:exclusive_lock`) + in-process `threading.RLock`.
- Never silently fall back to CPU-only; log and surface exact `ollama ps` GPU/CPU split and device decisions.
- Pass `think: false` for fast structured tasks (query decomposition, JSON extraction, Ragas judge).

---

## 4. Module Boundaries & Durable Workspace Index-Generation

### Module Layout (`server/app/`)
- `api/` — Thin HTTP/SSE routers (`health`, plus `auth`, `workspaces`, `documents`, `chat`, `rag`, `eval`, `analytics` in later phases)
- `core/` — `config`, `logging`, `storage_diagnostic`, `storage`, `database`, `redis_client`, `gpu_manager`
- `models/`, `schemas/`, `repositories/`, `services/`
- `rag/` (`embeddings/`, `retrieval/`, `reranking/`, `generation/`, `citations/`)
- `ingestion/`, `evaluation/`, `workers/`

### Durable Workspace Index-Generation & Coordinated Deletion Cleanup
1. `workspace_index_state` in PostgreSQL stores `workspace_id (PK)`, `index_generation (BIGINT)`, `chunk_count`, `last_rebuilt_at`, `updated_at`.
2. Every chunk/token insert, update, or delete increments `index_generation` **in the exact same PostgreSQL transaction**.
3. Post-commit, FastAPI/Celery best-effort updates Memurai/Redis (`SET bm25:gen:{ws} {gen}` + `PUBLISH bm25:invalidate`).
4. On query, FastAPI checks Memurai/Redis for fast invalidation, **and** durably reconciles against PostgreSQL whenever the key is missing, Memurai is unreachable, or `BM25_RECONCILE_INTERVAL_SECONDS` (30s) has elapsed.
5. **Cross-Service Deletion Semantics (Coordinated Cleanup, Not Single ACID Txn)**: PostgreSQL, Qdrant, and local filesystem do **not** share a single distributed transaction. Deletion first commits DB cascade + `index_generation` bump atomically in PostgreSQL, then awaits Qdrant point deletion (`wait=True`), then deletes files on `D:`. Any partial failure durably logs a `document.cleanup_pending` audit event, and `POST /api/workspaces/{ws_id}/documents/reconcile-orphans` (admin) idempotently removes orphan Qdrant points verified by `check_workspace_index_consistency()`.

---

## 5. Security & Prompt-Injection Threat Model
- Workspace isolation & document visibility (`workspace` | `restricted`) enforced backend-side on DB, Qdrant, BM25, preview, and chat.
- `argon2id` password hashing + JWT access/refresh in `HttpOnly`, `SameSite=Lax` cookies with server-side revocation.
- Magic-byte MIME validation, size cap, SHA-256 deduplication, path-traversal-safe local storage keys.
- Explicit `<evidence>` data-boundary tags against prompt injection + backend `CitationValidator` rejecting fabricated citations.
- Zero raw document text or secrets in logs; Ollama (`127.0.0.1:11434`) never exposed directly to the browser.

---

## 6. Architecture Decision Records (ADRs)

| ADR | Decision | Rationale |
|---|---|---|
| ADR-001 | **Windows-native dev stack** (no WSL2 / no Docker Desktop) | Preserves scarce `C:` space (`~14.7 GiB` free), eliminates WSL2 VHDX overhead, keeps direct CUDA access on RTX 3050. |
| ADR-002 | Optional `docker-compose.yml` for Linux/cloud prod | Clean path to containerized deployment without penalizing local Windows developer workflow. |
| ADR-003 | Portable PostgreSQL 16 ZIP (`D:\rag\runtime\postgres`, `D:\rag\data\postgres`) | Zero admin rights, zero `C:` writes, reproducible `initdb`/`pg_ctl` lifecycle scripts. |
| ADR-004 | Standalone `qdrant.exe` (`D:\rag\data\qdrant`) | Enables concurrent FastAPI + Celery access via HTTP/gRPC without embedded-mode file-lock contention. |
| ADR-005 | **Memurai Developer Edition** for Windows dev Redis broker | Maintained native Windows RESP server compatible with Celery 5.4; dev-only limits documented; prod Linux uses Redis 7. |
| ADR-006 | Celery `--pool=solo --concurrency=1` in dev | Windows lacks `fork()`; matches sequential RTX 3050 GPU policy. Linux prod uses prefork for I/O + solo/concurrency=1 for GPU queues. |
| ADR-007 | PostgreSQL `workspace_index_state` + Redis/Memurai fast invalidation | Guarantees zero stale BM25 results across Celery, FastAPI, crashes, and broker restarts. |
| ADR-008 | Docling + RapidOCR (ONNX) behind `OCRAdapter` ABC | Zero extra Windows binary required; offline once ONNX weights are cached on `D:`. |
| ADR-009 | Bundled `pdfjs-dist` viewer | Offline exact page navigation and quoted-excerpt highlight overlay with zero CDN dependencies. |
| ADR-010 | `Qwen3 4B Q3_K_M` + sequential GPU lock + logged partial offload | Matches mandatory model/quantization while respecting 4GB VRAM realities transparently. |
