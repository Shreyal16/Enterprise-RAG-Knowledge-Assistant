# Implementation Plan & Phase Tracker

Tracks completion, acceptance criteria, and verification evidence for each sequential phase.

## Status Summary

| Phase | Title | Status | Gate Approved |
|---|---|---|---|
| 0 | Repository inspection, architecture & monorepo skeleton | **Complete** | Approved |
| 1 | Local AI environment, D: drive setup, quantization verification & benchmarking | **Complete & Benchmarked** | Pending Final Sign-off |
| 2 | Application foundation — **Windows-native dev** (PostgreSQL 16.16, Qdrant v1.21.0, Memurai 4.1.2, Celery 5.7.0 `--pool=solo`, FastAPI, React/Vite) | **Complete & Live-Verified** | Approved |
| 3 | Authentication, workspaces, RBAC & document library UI | **Complete & Browser-Verified** | Approved |
| 4 | Document ingestion pipeline (Docling + RapidOCR, chunking, embeddings, Qdrant, durable BM25) | **Complete, Verified & Browser-Tested (Offline)** | Awaiting Final Approval |
| 5 | Advanced hybrid retrieval (dense, BM25, RRF, CrossEncoder rerank, diagnostics + Retrieval Lab UI) | **Complete, Verified & Browser-Tested (Offline)** | Awaiting Approval |
| 6 | Grounded generation, citation validation, SSE streaming & bundled `pdfjs-dist` chat UI | Pending | — |
| 7 | Multi-document reasoning (comparison, synthesis, conflict detection) | Pending | — |
| 8 | Local RAG evaluation (Ragas + deterministic metrics + synthetic sample corpus) | Pending | — |
| 9 | Analytics dashboard, workspace admin, audit logs & diagnostics UI | Pending | — |
| 10 | Security hardening, full tests, offline verification & optional Linux/cloud Docker deployment | Pending | — |

---

## Phase 0 Acceptance Criteria
- [x] Workspace and hardware inspected honestly
- [x] `ARCHITECTURE.md` created and revised for Windows-native development
- [x] `IMPLEMENTATION_PLAN.md` created and revised
- [x] `.env.example`, `.gitignore`, `README.md` updated with `D:\rag\data\*`, `D:\rag\runtime\*`, and `D:\rag\storage\*`
- [x] Monorepo directory skeleton created under `d:\rag`

## Phase 1 Acceptance Criteria
- [x] `OLLAMA_MODELS=D:\rag\storage\models\ollama` and all HF/Torch/SentenceTransformers/pip/npm cache env vars persisted on `D:` (User registry)
- [x] Ollama `v0.40.26` installed to `D:\Ollama` (`3.726 GiB`) and running on `127.0.0.1:11434` (RTX 3050: `cuda_v13`, compute `8.6`, `3.2 GiB` available)
- [x] `Qwen3-4B-Q3_K_M.gguf` verified (`file_type_id=12 / MOSTLY_Q3_K_M`, 398 tensors, `1.933 GiB`) and registered as `qwen3-4b-q3`
- [x] `nomic-embed-text` (`274 MB`, `768` dims) verified locally via Ollama
- [x] CUDA PyTorch `2.6.0+cu124` (`cuda: True`) + `sentence-transformers` installed in `D:\rag\.venv` (`4.879 GiB`); `CrossEncoder` cached in `D:\rag\storage\models\reranker` (`0.086 GiB`)
- [x] Full offline (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`) multi-context (`1024/2048/4096`) + embedding + CrossEncoder + sequential GPU cycle benchmarks recorded in `BENCHMARKS.md`
- [x] Verified zero model bloat on `C:` (`C:\Users\HP\.ollama` = `2.5 KB`; `C:` free `14.68 GiB`; `D:` free `50.05 GiB`)

## Revised Phase 2 Acceptance Criteria (Windows-Native — NO WSL2 / NO Docker Desktop)
- [x] **PostgreSQL 16 (native Windows portable ZIP)**: `PostgreSQL 16.16` extracted to `D:\rag\runtime\postgres` (`0.91 GiB`), initialized at `D:\rag\data\postgres` (`0.047 GiB`, zero admin), `enterprise_rag` DB created, Alembic `0001_initial_schema (head)` migrated cleanly (all 15 tables incl. `workspace_index_state`)
- [x] **Qdrant (native Windows binary)**: `qdrant.exe v1.21.0` extracted to `D:\rag\runtime\qdrant` (`0.086 GiB`), configured with `storage_path: D:/rag/data/qdrant` & `telemetry_disabled: true`, HTTP `6333` `/healthz` returns `200`, `collections`/`aliases`/`snapshots`/`raft_state.json` created on `D:`
- [x] **Memurai Developer Edition (native Windows Redis-compatible broker)**: `v4.1.2` (SHA-256 verified) unpacked portably to `D:\rag\runtime\memurai` (`0.022 GiB`), `dir D:/rag/data/redis` with AOF (`appendonlydir`) + RDB (`dump.rdb`) persistence confirmed, `PING -> PONG`, dev-only constraints documented (10-day uptime auto-stop, non-production)
- [x] **Celery 5.7.0 + `redis-py 6.4.0` + Memurai Live Verification**: Caught & fixed `kombu 5.7.0` `VersionMismatch` (`redis>=6.1.0` required; upgraded from `5.3.1` → `6.4.0` and updated `requirements.txt`). Verified `--pool=solo --concurrency=1`: dispatch (`ping`, `echo_add`), acknowledgement, retry recovery (`retry_probe` failed 2x, succeeded on attempt 3), permanent failure state (`FAILURE` on `fail_probe`), and graceful shutdown (`control.broadcast('shutdown')` → exit code `0`)
- [x] **FastAPI (native Windows)**: Verified via live `TestClient(app)` against all running services — `/api/health/summary` returned `status: "ok"` across all 7 components (`api`, `postgres`, `redis`, `qdrant`, `ollama`, `llm_model`, `embedding_model`) and `storage_all_on_required_drive: true`
- [x] **React + Vite (native Windows Node.js)**: `npm install` (cache on `D:`) + `vite build` passed (`4.07s`, `dist/assets/index-ZfOgQmY_.js 251.44 kB`, zero CDN/remote URLs). *(Note: `npm audit` reported 8 advisories / `recharts@2.x` deprecation — tracked for cleanup, not forced blindly.)*
- [x] **Ollama (native Windows CUDA)**: Existing `D:\Ollama` (`v0.40.26`) serving `qwen3-4b-q3` and `nomic-embed-text` reported `ok` in `/api/health/ollama`
- [x] **Service Lifecycle Scripts**: Created & syntax-verified `start_services.ps1`, `stop_services.ps1`, `status_services.ps1`, and `health_check.ps1`; live-verified `status_services.ps1` (`238.6 MB` total RAM for all 4 services) and `health_check.ps1`
- [x] **D: Drive Audit**: `storage_diagnostic.py` reported `25/25` resolved paths on `D:`, zero warnings, `C:` free `14.56 GiB` (vs `14.88 GiB` baseline), `D:` free `48.30 GiB`
- [x] **Automated Tests**: `pytest server/app/tests/unit server/app/tests/integration_local` → **`11 passed in 5.42s`** (6 unit + 5 live zero-mock integration tests)
- [x] **Optional Docker Config Preserved**: `docker-compose.yml` retained strictly as optional Linux/cloud deployment configuration

## Phase 3 Acceptance Criteria
- [x] `argon2id` password hashing + JWT access & refresh tokens in `HttpOnly`, `SameSite=Lax` cookies with server-side refresh rotation & revocation (`app/core/security.py`, `app/api/auth.py`)
- [x] Workspace CRUD, RBAC (`admin`, `editor`, `viewer`), member management (last-admin protection), and atomic `workspace_index_state(index_generation=0)` initialization on creation (`app/api/workspaces.py`)
- [x] Multi-file document upload with extension allowlist, magic-byte validation (`PDF`, `DOCX`, `PPTX`, `TXT`, `MD`), size cap, SHA-256 deduplication, atomic write to `D:\rag\storage\documents`, visibility (`workspace` | `restricted`), search/filter, inline preview, and safe delete (`app/api/documents.py`, `app/services/document_service.py`)
- [x] Audit events recorded for auth, workspace membership, document upload & deletion (no secrets or document contents logged)
- [x] React UI: `AuthPage`, `AuthContext` (silent `/auth/refresh` on `401`), `WorkspaceContext`, `WorkspacesPage`, `DocumentsPage` (drag-and-drop multi-file upload, dup/rejected summary, search/filters, visibility toggle, preview modal, delete), workspace switcher & logout in `AppLayout`
- [x] Real PostgreSQL 16 + `D:\rag\storage\documents` API test suite (`test_phase3_auth_docs.py`) + unit tests → **`7 passed in 1.91s`**
- [x] `npm run build` passed (`4.57s`, zero remote URLs in `client/`)
- [x] Final 3-check browser smoke test passed (`3/3 PASS`: zero unnecessary `/auth/refresh` on initial load, clean `/workspaces` subtitle, logout URL reset to `/`)

## Phase 4 Acceptance Criteria
- [x] Pluggable `OCRAdapter` ABC (`RapidOCRAdapter` default ONNX, `TesseractAdapter` swappable) in `app/ingestion/ocr.py`
- [x] Local `Docling` parser (`enable_remote_services=False`) + smart digital-vs-scanned PDF routing (never runs OCR unnecessarily on digital PDFs) + page-exact guard preserving distinct page numbers (`app/ingestion/parser.py`)
- [x] Structure-aware chunker preserving headings, page numbers, table integrity, deterministic `uuid5` `chunk_id`, `content_hash`, and BM25 tokenizer retaining IDs/dates/acronyms (`app/ingestion/chunker.py`)
- [x] `OllamaEmbeddingProvider` (`nomic-embed-text`, `search_document:`/`search_query:` prefixes, batching, retries, strict `768`-dim check, `SharedGpuResourceManager` lock) in `app/rag/embeddings/provider.py`
- [x] `QdrantStore` shared HTTP client (`enterprise_chunks`, payload indexes on `workspace_id`, `document_id`, `visibility`, idempotent upsert/delete, scroll consistency audit) in `app/rag/retrieval/qdrant_store.py`
- [x] Durable `bump_workspace_index_generation()` inside the exact same PostgreSQL transaction as chunk inserts/deletes + post-commit best-effort Memurai invalidation (`app/repositories/index_state_repo.py`)
- [x] Celery `ingest_document` state machine (`UPLOADED → QUEUED → PARSING → CHUNKING → EMBEDDING → INDEXING → INDEXED | FAILED`, exponential retry backoff) + `/reindex`, `/retry`, `/status`, `/index-consistency` APIs + live polling/progress UI in `DocumentsPage.jsx`
- [x] CUDA PyTorch restored after Docling install (`torch==2.6.0+cu124`, `torchvision==0.21.0+cu124`, `cuda: True`) and documented in `requirements-ai.txt`
- [x] **Offline** (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`) real unit + E2E ingestion tests (`test_phase4_chunker.py`, `test_phase4_ingestion_e2e.py`) → **`9 passed in 25.06s`**
- [x] Frontend `vite build` passed (`2.67s`)
- [x] **Final Phase 4 Verification Gate**:
  - [x] `pip check` clean; `torch 2.6.0+cu124` + `torchvision 0.21.0+cu124` + offline `CrossEncoder` CUDA test passed (`infrastructure/pip-constraints-cuda.txt` added)
  - [x] Coordinated cleanup semantics documented in `ARCHITECTURE.md`; durable `document.cleanup_pending` audit event + `reconcile_workspace_orphans()` + `POST /reconcile-orphans` implemented and fault-injection tested
  - [x] 10-fixture offline suite (`test_phase4_fixtures_and_security.py`): multi-col PDF, table PDF, mixed digital/scanned PDF, 8-page PDF, DOCX, PPTX, TXT, MD, malformed PDF graceful `FAILED`, Qdrant payload security filter regression, Memurai key-loss recovery → **PASS (`41.71s`)**
  - [x] Real Phase 4 browser E2E (`5636dc49-852a-4335-918f-d1921f41f2bb`): **`10/10` functional checks passed**, `0` console errors, `0` unexpected network errors, post-delete PG/Qdrant consistency verified (`consistent: True`, `2 == 2`, `0` orphans, `gen #4`)

## Phase 5 Acceptance Criteria
- [x] Permission-aware `QdrantDenseRetriever` hydrating canonical PG text (`app/rag/retrieval/dense.py`)
- [x] Durable PostgreSQL-backed `PostgresBM25Retriever` using `BM25Plus` (positive IDF on small corpora, gated on actual token hits) with Memurai fast invalidation + automatic PG `workspace_index_state.index_generation` reconciliation (`app/rag/retrieval/bm25.py`)
- [x] `reciprocal_rank_fusion()` deduplicating and preserving component scores/ranks/sources (`app/rag/retrieval/rrf.py`)
- [x] `CrossEncoderReranker` via `SharedGpuResourceManager` (CUDA-first, explicit logged CPU fallback, VRAM release) (`app/rag/reranking/cross_encoder.py`)
- [x] Heuristic `analyze_query()` (skips LLM for simple queries) + opt-in Qwen3 `think: false` query rewrite (`app/rag/retrieval/query_understanding.py`)
- [x] `select_context_chunks()` (content-hash dedup, token budget, multi-doc diversity, `C1..Cn` IDs) (`app/rag/retrieval/context_selector.py`)
- [x] `/api/workspaces/{ws_id}/rag/retrieve` & `/diagnostics` routes (`app/api/rag.py`)
- [x] **Retrieval Diagnostics Lab UI** (`/retrieval`) with hyperparameter controls, stage tabs, GPU/BM25 telemetry, and latency breakdown (`client/src/pages/RetrievalLabPage.jsx`)
- [x] Unit + live offline E2E tests (`test_phase5_rrf_and_selector.py`, `test_phase5_hybrid_retrieval_e2e.py`) → **`11/11` unit + `1/1` live offline E2E PASS (`33.88s`)**
- [x] Real Phase 5 browser E2E (`29bae951-cda5-4800-be9c-395d23111761`): **`8/8` checks passed**, `0` console errors, verified CUDA reranker, BM25 exact ID, Memurai cache hit, PG reconciliation, viewer isolation across all 5 tabs, and reranker disable toggle
- [x] Frontend `vite build` passed (`4.98s`)
