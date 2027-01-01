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
| 6 | Grounded generation, citation validation, SSE streaming & bundled `pdfjs-dist` chat UI (+ OCR coordinate highlighting) | **Complete, Verified & Browser-Tested (Offline)** | Approved |
| 7 | Multi-document reasoning (comparison, synthesis, conflict detection) | **Complete, Verified & Browser-Tested (Offline)** | Approved |
| 8 | Local RAG evaluation (Ragas + deterministic metrics + synthetic sample corpus) | **Complete, Verified & Browser-Tested (Offline)** | Approved |
| 9 | Analytics dashboard, workspace admin, audit logs & diagnostics UI | **Complete, Verified & Browser-Tested (Offline)** | Approved |
| 10 | Security hardening, offline verification script, full regression pass & docs *(deployment deferred)* | **Complete (Deployment Deferred)** | Final Report |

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

## Phase 6 Acceptance Criteria
- [x] Local-only `OllamaModelManager` (`qwen3-4b-q3`, `num_ctx=2048`, `think=False` default, `SharedGpuResourceManager` lock, `ollama ps` GPU/CPU split logging, OOM retry at `num_ctx=1024` for both sync and streaming generation) (`app/rag/generation/ollama_manager.py`)
- [x] Hardened grounded system prompt (`<evidence>` boundary escaping, prompt-injection defense, abstention phrasing, contradiction reporting, non-authoritative history) (`app/rag/generation/prompt_builder.py`)
- [x] Backend-enforced citation validator stripping fabricated `[C#]` tags, mapping verified IDs to canonical chunk metadata & excerpts, and detecting abstentions (`app/rag/citations/validator.py`)
- [x] Conversation CRUD, SSE streaming (`POST /api/workspaces/{ws_id}/conversations/{conv_id}/messages/stream`), fast abstention path, audit events, and thumbs up/down feedback persistence with ownership/workspace enforcement (`app/api/chat.py`, wired in `app/main.py`)
- [x] React `ChatPage.jsx` (`/chat`), SSE `streamChatMessage()` client with CSRF + silent `/auth/refresh` retry (`client/src/services/api.js`), and bundled `pdfjs-dist` `PdfCitationViewer.jsx` using local Vite worker (`pdf.worker.min-*.mjs`, zero CDN) with exact page jump & excerpt highlight overlay
- [x] Unit tests (`test_phase6_citations_and_prompt.py`) → **`4 passed in 0.10s`**
- [x] Offline live E2E test (`test_phase6_rag_generation_e2e.py`) → **`1 passed in 38.28s`** (2-page PDF page-2 exact citation, `44.46 tok/s`, `83.3% GPU / 16.7% CPU`, prompt-injection ignored, unanswerable abstention with `0` citations, feedback + history persisted)
- [x] Frontend `vite build` passed (`5.45s`, local `pdf.worker.min-yatZIOMy.mjs 1,375.84 kB`, zero external CDN/font URLs in `src/`, `index.html`, and `dist/`)
- [x] Real Phase 6 browser E2E (`fc975247-a4d8-4978-a08f-8d053e05d4ca`): **`12/12` steps passed**, `0` console errors, `0` unexpected failed requests post-login; verified SSE streaming, inline `[C1]` pill, bundled `pdfjs-dist` split view on `p. 2 / 2` with amber highlight overlay, Copy, Feedback, `Insufficient Evidence` abstention badge, reload persistence, auto-title, `New Conversation`, and Delete. Verified live warm-LLM `rerank:cpu` fallback (`3642.7 ms` total) when `qwen3-4b-q3` held VRAM.
- [x] **OCR-Coordinate Citation Highlighting Extension** (scanned & rotated PDFs):
  - [x] `RapidOCRAdapter.extract_regions_from_image()` preserves text, confidences, 4-point polygons, bboxes, image dimensions, render scale, and PDF page rotation; Alembic migration `0002_chunk_ocr_regions` applied to PG 16; Qdrant payloads record `has_ocr_regions` & `ocr_region_count`
  - [x] Propagated `ocr_meta` through `chunker.py`, `dense.py`, `bm25.py`, `rrf.py`, and IDF-weighted `validator.py` (`highlight_strategy`: `ocr_bbox` | `text_layer` | `unavailable`)
  - [x] `PdfCitationViewer.jsx`: per-page strategy selection, SVG `<polygon>` overlay with rotation-aware transform + `Rotate clockwise` control, fit-to-width default zoom, auto-scroll, and honest warning when OCR coordinates are unavailable (original PDFs untouched)
  - [x] Unit tests (`8 passed in 0.14s`) + 5-fixture offline E2E (`test_ocr_coordinates_e2e.py`: single-line, multi-line, mixed digital/scanned, rotated `90°`, multi-page w/ intact SHA-256 → **`1 passed in 41.89s`**) + browser screenshot verification on `Major Issues in Data Mining.pdf` `p.2` (`OCR Regions (11)`) & `rotated_90_scan.pdf` (`OCR Regions (2)`, `page rot 90°`)

## Phase 7 Acceptance Criteria
- [x] Heuristic multi-doc intent detection (`comparison`, `version_diff`, `conflict_detection`, `synthesis`, `single`), year/filename-aware query decomposition, permission-aware per-document retrieval with round-robin balancing, coverage tracking (`covered` vs `uncovered`), deterministic numeric conflict hints, and document-grouped grounding prompts (`app/rag/reasoning/multi_doc.py`)
- [x] Wired into `app/api/chat.py` (`reasoning_mode`: `auto` | `multi` | `single`, `reasoning` SSE event, persisted `model_meta.multi_doc`, adaptive `num_ctx=4096` recommendation for large multi-doc sets)
- [x] React `ChatPage.jsx`: Mode selector, `Document Scope` picker, Multi-Doc Reasoning Card (intent badge, `Covered X/Y docs`, doc chips, uncovered doc warning, numeric difference hints)
- [x] Unit tests (`test_phase7_multi_doc.py`) → **`6 passed in 1.65s`** (independent intents, unrelated unit non-pairing, `version_change` vs `potential_contradiction`, missing year/unindexed/inaccessible tracking, 5-stage coverage requiring supported citations, smart doc-type+year matching)
- [x] Offline live E2E test (`test_phase7_multi_doc_e2e.py`) → **`1 passed in 81.88s`** (version diff + missing `2027` + `FAILED` doc → `coverage_complete=False`, scoped genuine contradiction `api_timeout` `30s` vs `60s`, unanswerable multi-doc abstention `supported=[]`, **4-role RBAC matrix**: Owner=ALLOW, Admin=ALLOW, Non-Owner Editor=BLOCK, Viewer=BLOCK even with raw UUID in `document_ids`)
- [x] Safe local Markdown renderer (`client/src/components/MarkdownMessage.jsx`, zero CDN, zero `dangerouslySetInnerHTML`) + Vitest XSS/GFM suite → **`2 passed in 1.27s`**
- [x] Frontend `vite build` passed (`7.01s`, zero external URLs)
- [x] Real Phase 7 final browser E2E (`7862f116-c2b2-4b49-b9a9-3d21e685cb62`): **`0` console errors, `0` post-auth failed requests**; verified Test A (`Req:3 Avail:5 Idx:5 Ret:3 Sup:3`, **6** `Version Change` badges, zero false vacation-vs-carryover pairings, actual rendered `<h3>`/`<strong>`/`<table>`/`<li>` + `9` clickable `[C#]` pills) and Test B (`Req:2 Avail:2 Idx:2 Ret:2 Sup:2`, **`Potential Contradiction`** badge for `API / Request Timeout (second)` `30s` vs `60s` with evidence excerpts, smooth citation viewer open).

## Phase 8 Acceptance Criteria
- [x] Pure deterministic IR & grounding metrics (`Recall@K`, `Context Precision/AP@K`, `MRR`, `NDCG@K`, `Key Fact Recall`, `Citation Validity Rate`, `Abstention Accuracy`, `cosine_similarity`) (`app/evaluation/metrics.py`)
- [x] 100% local evaluation engine (`qwen3-4b-q3` JSON judge for `faithfulness`/`factual_correctness` + `nomic-embed-text` cosine relevancy, zero hosted APIs, honest `ragas` availability reporting) (`app/evaluation/evaluator.py`)
- [x] Idempotent 7-category synthetic enterprise corpus & dataset seeder (`simple_factual`, `multi_document`, `exact_keyword`, `table_based`, `conflicting_docs`, `version_diff`, `unanswerable`) (`app/evaluation/sample_corpus.py`)
- [x] Evaluation API (`capabilities`, `seed-sample`, datasets CRUD, runs history/detail/execute) wired in `app/main.py` (`app/api/evaluation.py`)
- [x] React Recharts Evaluation Dashboard (`/evaluation`): honest limitations banner, KPI cards, metrics BarChart, cross-run config comparison BarChart, run history table, and failed-case inspector (`client/src/pages/EvaluationPage.jsx`)
- [x] Unit tests (`test_phase8_eval_metrics.py`) → **`3 passed in 1.51s`**
- [x] Offline live E2E (`test_phase8_eval_e2e.py`) → **`1 passed in 120.21s`** (7 seeded docs, 2 runs: `Rerank ON + Judge` `pass=1.0`, `faith=1.0`, `recall=1.0`, `prec=1.0`, `rel=0.9207`, `mrr=1.0`, `ndcg=1.0`, `cite_valid=1.0`, `abst=1.0`, `avg=9923.9 ms` vs `Rerank OFF` `avg=4784.5 ms`)
- [x] Frontend `vite build` passed (`6.20s`, zero CDNs)
- [x] Real Phase 8 browser E2E (`20a86e53-ca1c-4872-913c-b98abbf717f7`): **`0` console errors, `0` post-auth failed requests**; verified seeding, both runs (`8669.7 ms` vs `5200.8 ms`), both Recharts charts side by side (`6` SVGs), KPI cards, `Show Failed Only` toggle, and all 7 case categories.

## Phase 9 Acceptance Criteria
- [x] Live analytics API (`summary`, `query-stats`, RBAC-filtered paginated `activity` audit log) wired in `app/main.py` (`app/api/analytics.py`) — zero hardcoded metrics; non-admins never see restricted doc counts/chunks or restricted `document.*` audit events
- [x] Recharts `DashboardPage.jsx` (`/`, replacing final placeholder route): 5 primary KPI cards, Document Status BarChart, 14-day Query Activity BarChart, live RTX 3050 GPU/VRAM/Ollama allocation telemetry panel, Latest Evaluation Snapshot card, Failed Ingestion Jobs panel, and filterable/paginated Audit Log table
- [x] Phase 8 polish applied: `EvaluationPage.jsx` displays `—` for Faithfulness when `use_llm_judge === false` (instead of averaging the single deterministic unanswerable case as `100%`)
- [x] Live offline E2E (`test_phase9_analytics_e2e.py`) → **`1 passed in 8.00s`** (real doc counts, chunks, failed job, chat stats, feedback satisfaction, restricted RBAC isolation for counts/chunks/audit logs, live GPU telemetry)
- [x] Frontend `vite build` passed (`7.21s`, zero CDNs)
- [x] Real Phase 9 browser E2E (`982a8ed7-0a56-46a4-9c16-212af0dd3fc0`): **`0` console errors, `0` post-auth failed requests**; verified `Fast Baseline` `Faithfulness: —`, live KPIs (`7` docs, `7` chunks, `avg ingest 2140.9 ms`, `1/1` conv/query, `100%` satisfaction, `49.21 tok/s`, `1523.7 ms` LLM), both Recharts charts, GPU/VRAM bar (`3365/4096 MiB`), `qwen3-4b-q3:latest` `83.3% GPU / 16.7% CPU`, and audit log filtering (`11` → `1` → `11`).

## Phase 10 Acceptance Criteria *(Deployment Deferred)*
- [x] Hardened browser security headers middleware added in `app/main.py` (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`)
- [x] Static zero-cloud, zero-CDN, XSS & unsafe-pattern audit passed across all source & `dist/` files (0 hits)
- [x] Automated offline verifier created (`infrastructure/scripts/verify_offline.py` + `verify_offline.ps1`)
- [x] Dependency & CUDA integrity check: `pip check` clean; `torch 2.6.0+cu124`, `torchvision 0.21.0+cu124`, `cuda: True`
- [x] Full Python unit regression suite (`server/app/tests/unit`) → **`28 passed in 1.65s`**
- [x] Full Vitest frontend suite (`client/`) → **`2 passed in 0.98s`**
- [x] `README.md` and `IMPLEMENTATION_PLAN.md` updated with final architecture, commands, and offline verification procedure
- [ ] Production deployment *(explicitly deferred by user request)*
