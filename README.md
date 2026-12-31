# Enterprise AI Knowledge Assistant — Fully Local Advanced RAG

A production-oriented, **100% local** enterprise AI knowledge assistant built for privacy, verifiable source citations, hybrid retrieval, CrossEncoder reranking, multi-document reasoning, and local RAG evaluation — optimized for **Windows-native local development** (no WSL2, no Docker Desktop required) on an **RTX 3050 Laptop GPU (4GB VRAM)** with **all persistent data, runtimes, models, caches, uploads, exports, and logs on `D:`**.

## Zero Cloud AI Guarantee

- **LLM**: `Qwen3 4B Q3_K_M` (exact GGUF verified via binary header & `ollama show`, local alias `qwen3-4b-q3`)
- **Embeddings**: `nomic-embed-text` (`768` dims) via local Ollama
- **Reranking**: `cross-encoder/ms-marco-MiniLM-L-6-v2` via local Sentence Transformers (`CUDA` + logged fallback)
- **Parsing & OCR**: `Docling` (remote services disabled) + `RapidOCR` (pluggable `OCRAdapter` for Tesseract)
- **Database**: Native Windows **PostgreSQL 16** (portable ZIP binaries on `D:\rag\runtime\postgres`, cluster on **`D:\rag\data\postgres`**)
- **Vector DB**: Native Windows **`qdrant.exe`** (binaries on `D:\rag\runtime\qdrant`, storage on **`D:\rag\data\qdrant`**)
- **Broker / Cache**: Native Windows **Memurai Developer Edition** (Redis wire-compatible, persistence on **`D:\rag\data\redis`**; dev-only: 10-day uptime limit, non-production; Linux prod uses Redis 7)
- **Task Worker**: Native Windows **Celery 5.4** (`--pool=solo --concurrency=1`)
- **Lexical Search**: PostgreSQL-backed `rank-bm25` with persistent `workspace_index_state.index_generation` + Memurai/Redis fast invalidation
- **Evaluation**: `Ragas` with local Ollama adapters + deterministic retrieval metrics (`Recall@K`, `MRR`, `NDCG@K`, `Citation Validity Rate`)
- **Frontend**: React.js (JavaScript), Vite, Tailwind CSS, bundled `pdfjs-dist` (zero remote fonts or CDNs)

## D: Drive Storage Layout

| Purpose | Path |
|---|---|
| Native service binaries | `D:\rag\runtime\{postgres,qdrant}` & `D:\Ollama` |
| Persistent service data | `D:\rag\data\{postgres,qdrant,redis}` |
| App uploads, exports, logs | `D:\rag\storage\{documents,exports,logs,tmp,sample_docs}` |
| Local AI models | `D:\rag\storage\models\{ollama,llm,reranker,docling,rapidocr}` |
| Python/HF/Torch/pip/npm caches | `D:\rag\storage\cache\{huggingface,sentence_transformers,torch,pip,npm}` |
| Python virtualenv | `D:\rag\.venv` |

> **WSL2 & Docker Desktop are NOT required for local Windows development.**
> `docker-compose.yml` is retained strictly as an **optional** deployment configuration for Linux/cloud self-hosting.

## Quick Commands (Windows PowerShell)

```powershell
# Storage & D: drive diagnostic
D:\rag\.venv\Scripts\python.exe D:\rag\infrastructure\scripts\storage_diagnostic.py

# Run real offline GPU/model benchmarks
D:\rag\.venv\Scripts\python.exe D:\rag\infrastructure\scripts\benchmark_models.py --ctx 1024,2048,4096 --write-markdown

# Start FastAPI backend (native Windows)
D:\rag\.venv\Scripts\uvicorn.exe app.main:app --app-dir D:\rag\server --host 127.0.0.1 --port 8000 --reload

# Start Celery worker (native Windows dev)
D:\rag\.venv\Scripts\celery.exe -A app.workers.celery_app worker --loglevel=info --pool=solo --concurrency=1

# Start React + Vite frontend
npm --prefix D:\rag\client run dev
```

*Production Linux Celery worker alternative*: `celery -A app.workers.celery_app worker --loglevel=info --pool=prefork --concurrency=4 -Q default,ingestion` paired with a dedicated GPU queue `--pool=solo --concurrency=1 -Q gpu`.

See [ARCHITECTURE.md](ARCHITECTURE.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), and [BENCHMARKS.md](BENCHMARKS.md) for full details.
