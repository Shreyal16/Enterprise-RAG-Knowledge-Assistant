# Enterprise AI Knowledge Assistant — Fully Local Advanced RAG

A production-oriented, **100% local** enterprise AI knowledge assistant built for privacy, verifiable citations (including **OCR-coordinate polygon highlighting on scanned and rotated PDFs**), hybrid retrieval, CrossEncoder reranking, multi-document reasoning, local RAG evaluation, and real-time analytics — optimized for **Windows-native local development** (no WSL2, no Docker Desktop required) on an **RTX 3050 Laptop GPU (4GB VRAM)** with **all persistent data, runtimes, models, caches, uploads, exports, and logs on `D:`**.

## Zero Cloud AI & Offline Guarantee

- **LLM**: `Qwen3 4B Q3_K_M` (exact GGUF verified via binary header & `ollama show`, local alias `qwen3-4b-q3`)
- **Embeddings**: `nomic-embed-text` (`768` dims) via local Ollama (`search_document:` / `search_query:` prefixes)
- **Reranking**: `cross-encoder/ms-marco-MiniLM-L-6-v2` via local Sentence Transformers (CUDA-first, explicit logged CPU fallback)
- **Parsing & OCR**: `Docling` (remote services disabled) + `RapidOCR` preserving **4-point bounding boxes, confidence scores, image dimensions & PDF rotation** (pluggable `OCRAdapter` ABC for Tesseract)
- **Database**: Native Windows **PostgreSQL 16.16** (`D:\rag\runtime\postgres`, cluster on `D:\rag\data\postgres`, Alembic `0002_chunk_ocr_regions`)
- **Vector DB**: Native Windows **`qdrant.exe` v1.21.0** (`D:\rag\runtime\qdrant`, storage on `D:\rag\data\qdrant`, telemetry disabled)
- **Broker / Cache**: Native Windows **Memurai Developer Edition v4.1.2** (Redis-compatible, `D:\rag\data\redis`; dev-only: 10-day uptime limit, non-production; Linux prod uses Redis 7)
- **Task Worker**: Native Windows **Celery 5.7.0** (`--pool=solo --concurrency=1`) + `redis-py 6.4.0`
- **Lexical Search**: PostgreSQL-backed `BM25Plus` (`rank-bm25`) with persistent `workspace_index_state.index_generation` + Memurai fast invalidation
- **Evaluation**: 100% local `qwen3-4b-q3` JSON judge (`faithfulness`, `factual_correctness`) + `nomic-embed-text` cosine relevancy + deterministic IR metrics (`Recall@K`, `Context Precision`, `MRR`, `NDCG@K`, `Citation Validity`, `Abstention Accuracy`) + 7-category synthetic benchmark corpus *(optional `ragas` package not installed by default to protect CUDA PyTorch)*
- **Frontend**: React.js (JavaScript), Vite, Tailwind CSS, Recharts, Lucide React, **bundled `pdfjs-dist` worker**, pure-JSX XSS-safe Markdown renderer (zero CDNs, zero remote fonts, zero `dangerouslySetInnerHTML`)

## Key Capabilities

- **Auth, Workspaces & RBAC**: `argon2id` + JWT access/refresh in `HttpOnly`, `SameSite=Lax` cookies, double-submit CSRF + `Origin` validation, `admin` / `editor` / `viewer` roles, `workspace` vs `restricted` document visibility enforced at PostgreSQL, Qdrant, BM25, multi-doc reasoning, analytics, and audit-log layers.
- **Document Ingestion & Library (`/documents`)**: Multi-file drag-and-drop upload (PDF, DOCX, PPTX, TXT, MD), magic-byte validation, SHA-256 deduplication, async state machine (`UPLOADED → QUEUED → PARSING → CHUNKING → EMBEDDING → INDEXING → INDEXED | FAILED`), Retry/Re-index, visibility toggle, preview, delete with coordinated cleanup & orphan reconciliation.
- **Hybrid Retrieval Lab (`/retrieval`)**: Inspect dense (Qdrant), lexical (`BM25Plus`), RRF fusion, CUDA CrossEncoder reranking, and final context selection independently of LLM generation.
- **Grounded Chat & OCR Citation Viewer (`/chat`)**: SSE streaming answers, backend-enforced `[C#]` validation (strips fabricated tags), prompt-injection boundary escaping, abstention handling, Copy, 👍/👎 Feedback, bundled `pdfjs-dist` split viewer with **per-page highlighting strategy**:
  - `ocr_bbox`: SVG polygon overlays transformed into viewport space accounting for `scale`, intrinsic `/Rotate`, and live manual rotation
  - `text_layer`: line-grouped NFKC/space-insensitive highlights for digital PDFs
  - `unavailable`: honest notice when a scanned page lacks OCR coordinates (original PDFs are **never** modified)
- **Multi-Document Reasoning**: Intent detection (`comparison`, `version_diff`, `conflict_detection`, `synthesis`), year+doc-type query decomposition, round-robin per-document retrieval, **5-stage coverage** (`Requested`, `Available`, `Indexed`, `Retrieved`, `Supported`), and semantic **`Potential Numeric Differences`** distinguishing `Version Change` from `Potential Contradiction`.
- **RAG Evaluation (`/evaluation`)**: One-click 7-category benchmark seeder, configurable runs (`Rerank ON/OFF`, `Judge ON/OFF`, `Dense K`, `BM25 K`, `Final N`), Recharts metrics & cross-run comparison charts, Run History, and failed-case inspector.
- **Analytics Dashboard (`/`)**: Real PostgreSQL KPIs, Document Status & 14-day Query Activity charts, live RTX 3050 GPU/VRAM/temperature & `ollama ps` split telemetry, Latest Evaluation snapshot, Failed Jobs panel, and RBAC-filtered Audit Log.
- **System Diagnostics (`/diagnostics`)**: Live component health checks + `D:` drive storage audit.

## D: Drive Storage Layout

| Purpose | Path |
|---|---|
| Native service binaries | `D:\rag\runtime\{postgres,qdrant,memurai}` & `D:\Ollama` |
| Persistent service data | `D:\rag\data\{postgres,qdrant,redis}` |
| App uploads, exports, logs | `D:\rag\storage\{documents,exports,logs,tmp,sample_docs}` |
| Local AI models | `D:\rag\storage\models\{ollama,llm,reranker,docling,rapidocr}` |
| Python/HF/Torch/pip/npm caches | `D:\rag\storage\cache\{huggingface,sentence_transformers,torch,pip,npm}` |
| Python virtualenv | `D:\rag\.venv` (`torch 2.6.0+cu124`, `torchvision 0.21.0+cu124`, pinned via `infrastructure/pip-constraints-cuda.txt`) |

> **WSL2 & Docker Desktop are NOT required for local Windows development.**
> `docker-compose.yml` is retained strictly as an optional future Linux/cloud deployment configuration (deployment deferred).

## Quick Commands (Windows PowerShell)

```powershell
# Start / Stop / Status / Health of native services
.\infrastructure\scripts\start_services.ps1
.\infrastructure\scripts\status_services.ps1
.\infrastructure\scripts\health_check.ps1
.\infrastructure\scripts\stop_services.ps1

# Automated Offline & Zero-Cloud Security Verification
.\infrastructure\scripts\verify_offline.ps1

# D: drive storage diagnostic & real GPU/model benchmarks
D:\rag\.venv\Scripts\python.exe D:\rag\infrastructure\scripts\storage_diagnostic.py
D:\rag\.venv\Scripts\python.exe D:\rag\infrastructure\scripts\benchmark_models.py --ctx 1024,2048,4096 --write-markdown

# Start FastAPI backend, Celery worker & React/Vite dev server
D:\rag\.venv\Scripts\uvicorn.exe app.main:app --app-dir D:\rag\server --host 127.0.0.1 --port 8000
D:\rag\.venv\Scripts\celery.exe -A app.workers.celery_app worker --loglevel=info --pool=solo --concurrency=1
npm --prefix D:\rag\client run dev -- --host 127.0.0.1 --port 5173

# Run automated test suites
$env:PYTHONPATH = "D:\rag\server"; D:\rag\.venv\Scripts\pytest.exe D:\rag\server\app\tests\unit -v
npm --prefix D:\rag\client run test
```

*Production Linux Celery worker alternative*: `celery -A app.workers.celery_app worker --loglevel=info --pool=prefork --concurrency=4 -Q default,ingestion` paired with a dedicated GPU queue `--pool=solo --concurrency=1 -Q gpu`.

## Offline Verification Procedure
1. Run `.\infrastructure\scripts\verify_offline.ps1` (scans all backend, frontend, and `dist/` files for zero cloud AI APIs/CDNs/XSS/unsafe code; verifies `D:` storage & model assets; checks all local services + security headers; executes real `HF_HUB_OFFLINE=1` embedding, CrossEncoder, and `qwen3-4b-q3` inference).
2. Optionally disconnect Wi-Fi and open `http://127.0.0.1:5173` — upload a PDF, chat in `/chat`, inspect citations (digital or scanned OCR), and view `/evaluation` and `/`.

See [ARCHITECTURE.md](ARCHITECTURE.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), and [BENCHMARKS.md](BENCHMARKS.md) for architecture details and real hardware measurements.
