# Benchmarks — Real Local Hardware Measurements

> Last run: `2026-12-31T16:11:11.054812+00:00`
> Policy: **Zero fabricated numbers.** Any component not yet installed or executed is explicitly marked `PENDING`.

## Hardware & Environment Baseline

| Metric | Measured Value |
|---|---|
| GPU | `NVIDIA GeForce RTX 3050 Laptop GPU` |
| Total VRAM | `4096 MiB` |
| Baseline Used / Free VRAM | `1343 MiB` / `2620 MiB` |
| Driver Version | `610.91` |
| Ollama Reachable | `True` (`http://127.0.0.1:11434`) |
| GGUF Quantization Verified | `MOSTLY_Q3_K_M` (exact Q3_K_M: `True`) |

## Storage Locations (D: Drive Check)

All resolved paths on `D:`: **`True`**

| Key | Resolved Path | On D: | Exists |
|---|---|---|---|
| `STORAGE_ROOT` | `D:\rag\storage` | `True` | `True` |
| `DOCUMENTS_DIR` | `D:\rag\storage\documents` | `True` | `True` |
| `EXPORTS_DIR` | `D:\rag\storage\exports` | `True` | `True` |
| `LOGS_DIR` | `D:\rag\storage\logs` | `True` | `True` |
| `OLLAMA_MODELS` | `D:\rag\storage\models\ollama` | `True` | `True` |
| `LLM_GGUF_DIR` | `D:\rag\storage\models\llm` | `True` | `True` |
| `RERANKER_CACHE_DIR` | `D:\rag\storage\models\reranker` | `True` | `True` |
| `HF_HOME` | `D:\rag\storage\cache\huggingface` | `True` | `True` |

## Qwen3 4B Q3_K_M Context Window Benchmarks

| `num_ctx` | Status | Load (s) | Prompt tok/s | Gen tok/s | Total (s) | VRAM Before→After (MiB) | GPU/CPU Split | Temp (°C) |
|---|---|---|---|---|---|---|---|---|
| `1024` | ok | 4.315 | 3.85 | 57.56 | 20.6 | 1374→3635 | 100.0% GPU / 0.0% CPU | 60 |
| `2048` | ok | 4.546 | 301.68 | 47.81 | 7.118 | 1330→3476 | 83.3% GPU / 16.7% CPU (partial offload) | 59 |
| `4096` | ok | 4.511 | 276.13 | 36.8 | 7.952 | 1146→3666 | 75.9% GPU / 24.1% CPU (partial offload) | 61 |

## Embedding Benchmark (`nomic-embed-text`)

- Batch size: `8` | Dimensions: `768` | Latency: `18.148s` (`0.44 docs/s`) | VRAM: `1354→1174 MiB`

## Reranker Benchmark (`cross-encoder/ms-marco-MiniLM-L-6-v2`)

- Device used: `cuda` (CUDA available: `True`) | Load: `0.491s` | Rerank (8 pairs): `0.555s` | Top doc idx: `0` (score `6.3635`) | VRAM: `1120→1318 MiB`

## Sequential GPU Cycle (`embed → rerank → release → qwen3 generate`)

- **Total sequential cycle**: `12.421s` (`num_ctx=2048`)
  1. Embedding (`nomic-embed-text`, `keep_alive=0`): `4.135s`, dim=`768`, VRAM `1298→1288 MiB`
  2. Reranking (`CrossEncoder`, device=`cuda`): load=`0.346s`, infer=`0.016s`, VRAM `1288→1288 MiB` (after release)
  3. Generation (`qwen3-4b-q3`): `5.913s` (load=`5.155s`, `49.65 tok/s`), VRAM `1288→3712 MiB`, split=`83.3% GPU / 16.7% CPU`

## C: vs D: Storage Audit

- `D:\rag\storage\models\ollama`: `2.189 GiB`
- `D:\rag\storage\models\llm`: `1.933 GiB`
- `D:\rag\storage\models\reranker`: `0.086 GiB`
- `D:\rag\storage\cache`: `2.462 GiB`
- `C:\Users\<user>\.ollama\models` exists / size: `False` / `None GiB`

## Post-Docling PyTorch / CUDA / CrossEncoder Regression Check

- `pip check`: **`No broken requirements found.`**
- `torch`: **`2.6.0+cu124`** | `torchvision`: **`0.21.0+cu124`** | `cuda_available`: **`True`** (`NVIDIA GeForce RTX 3050 Laptop GPU`, CUDA `12.4`)
- Protection file added: `infrastructure/pip-constraints-cuda.txt`
- Offline `CrossEncoder` CUDA test (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`): load **`0.42s`**, 2-pair infer **`0.222s`**, scores `[+5.7255, -11.1832]` — **PASS**

## Phase 4 Multi-Format Offline Ingestion Verification

- `test_phase4_ingestion_e2e.py` (digital 2-page PDF + scanned image-only PDF + re-index + delete): **PASS (`25.06s` total w/ unit suite)**
- `test_phase4_fixtures_and_security.py` (multi-column PDF, table-heavy PDF, mixed digital/scanned PDF, 8-page PDF, DOCX, PPTX, TXT, MD, restricted doc filter, malformed PDF, Qdrant outage + orphan reconciliation, Memurai key-loss recovery): **PASS (`41.71s`)**

## Phase 5 Hybrid Retrieval Latencies (Measured Live via `/retrieval`, Offline)

| Scenario | Total | Dense (Qdrant) | BM25 (PG/`BM25Plus`) | Rerank (`CUDA`) | BM25 Cache State |
|---|---|---|---|---|---|
| Semantic query (cold BM25 + first rerank load) | `11501.6 ms` | `1959.4 ms` | `4.1 ms` | `9537.9 ms` | `rebuilt from PG` (`gen #3`) |
| Exact ID `XKCD-9042-BETA` (warm, Admin) | `2426.6 ms` | `2139.1 ms` | `1.1 ms` | `286.3 ms` | `cache hit (PG reconciled)` |
| Exact ID `XKCD-9042-BETA` (warm, Viewer isolated) | `2379.1 ms` | `2111.1 ms` | `1.6 ms` | `266.3 ms` | `cache hit (PG reconciled)` |
| Semantic query (rerank disabled) | `2067.4 ms` | `2066.8 ms` | `0.5 ms` | `0 ms` | `cache hit (Memurai)` |

## Phase 6 Grounded RAG Chat Latencies (Measured Live, Offline, `qwen3-4b-q3`)

| Scenario | End-to-End | LLM Latency | Gen Speed | GPU/CPU Split (`qwen3-4b-q3`) | Reranker Device | Outcome |
|---|---|---|---|---|---|---|
| E2E test — Page 2 parental leave (cold LLM) | `10427.3 ms` | `6822.9 ms` | `44.46 tok/s` | `83.3% GPU / 16.7% CPU` (`2228.1 / 2675.0 MiB`) | `cuda` | Cited `policy_2026.pdf` `p.2` (`[C1]`) |
| E2E test — Unanswerable Mars question | `3696.6 ms` | — | — | `83.3% GPU / 16.7% CPU` | `cuda` | `abstained=True`, `0` citations |
| Browser E2E — Page 2 parental leave (cold) | `14279.3 ms` | — | `28.66 tok/s` | `83.3% GPU / 16.7% CPU` | `cuda` | Cited `phase6_policy_2026.pdf` `p.2` |
| Browser E2E — Unanswerable Mars question | `5070.4 ms` | — | `36.59 tok/s` | `83.3% GPU / 16.7% CPU` | `cuda` | `Insufficient Evidence`, `0` citations |
| Browser E2E — Page 2 parental leave (warm LLM) | `3642.7 ms` | — | `35.98 tok/s` | `83.3% GPU / 16.7% CPU` | `cpu` (VRAM guard) | Transparent CPU rerank fallback kept warm GPU LLM fast |

## Phase 7 Multi-Document Reasoning Latencies (Measured Live, Offline, `qwen3-4b-q3`)

| Scenario | End-to-End | Gen Speed | GPU/CPU Split | Reranker Device | Outcome |
|---|---|---|---|---|---|
| E2E — 3 handbooks (`2024`/`2025`/`2026` + restricted memo) | `89787.9 ms` (cold LLM + 4 doc passes) | `43.23 tok/s` | `83.3% GPU / 16.7% CPU` | `cuda` | `version_diff`, `3/3` covered, `6` conflict hints, restricted doc blocked |
| Browser E2E — 3 handbooks comparison | `23086.3 ms` | `42.8 tok/s` | `83.3% GPU / 16.7% CPU` | `cpu` (VRAM guard) | `Multi-Doc Comparison`, `Covered 3/3 docs`, `6` hints, cited `[C1]`–`[C3]` |
| Comprehensive Gate E2E (7 docs, 4 roles, 7 queries) | `81.88 s` total | warm `1.69 s` stream | `83.3% GPU / 16.7% CPU` | `cpu` (VRAM guard at `243 MiB` free) | Version change vs contradiction, missing year + failed doc, 4-role RBAC PASS |

## Phase 8 Local RAG Evaluation Benchmarks (7-Category Enterprise Corpus, Offline)

| Run Config | Pass Rate | Faithfulness | Ctx Precision | Ctx Recall | Relevancy | MRR | NDCG@K | Cite Valid | Abstention | Avg Latency |
|---|---|---|---|---|---|---|---|---|---|---|
| E2E — `Rerank ON + Qwen3 Judge` | `100%` | `1.00` | `1.00` | `1.00` | `0.9207` | `1.000` | `1.000` | `1.00` | `1.00` | `9923.9 ms` |
| E2E — `Rerank OFF` (no judge) | `100%` | — | `1.00` | `1.00` | `—` | `1.000` | `1.000` | `1.00` | `1.00` | `4784.5 ms` |
| Browser — `Rerank ON + Judge` | `100% (7/7)` | `100%` | `100%` | `100%` | `92%` | `1.000` | `1.000` | `100%` | `100%` | `8669.7 ms` |
| Browser — `Rerank OFF` (no judge) | `100% (7/7)` | `100%`* | `100%` | `100%` | `92%` | `1.000` | `1.000` | `100%` | `100%` | `5200.8 ms` |

*\*When LLM judge is disabled, only the unanswerable abstention case records deterministic `faithfulness=1.0`; factual cases record `fact_recall`.*

## Recommended Runtime Settings (Finalized from Real Measurements)

- **Default chat context (`LLM_CONTEXT_SIZE=2048`)**: Best speed/context balance — **`301.68 tok/s` prompt eval**, **`47.81 tok/s` generation**, `7.12s` total, `83.3% GPU / 16.7% CPU` transparent partial offload (`3476 / 4096 MiB` VRAM, `59°C`).
- **Low-context fast mode (`num_ctx=1024`)**: Achieves **`100% GPU / 0% CPU`** (`57.56 tok/s`, `3635 MiB` VRAM) when a single concise passage fits.
- **High-context mode (`num_ctx=4096`)**: Works cleanly on 4GB VRAM with **`75.9% GPU / 24.1% CPU`** offload (`36.8 tok/s`, `3666 MiB` VRAM, `61°C`) — reserve for multi-document comparisons.
- **Sequential GPU policy confirmed**: `EMBEDDING_KEEP_ALIVE=0` + `RERANKER_UNLOAD_AFTER_USE=true` released `CrossEncoder` back to exact baseline VRAM (`1288→1288 MiB`) before loading `qwen3-4b-q3`.
- **Single request concurrency**: `LLM_NUM_PARALLEL=1`.
- **Observed limitations**:
  - `nomic-embed-text` cold batch-8 load took `18.148s` (subsequent warm load in sequential cycle was `4.135s`); during bulk ingestion keep Ollama loaded for the embedding batch and unload only when switching to reranking/LLM.
  - Note: First `num_ctx=1024` run showed `3.85 tok/s` prompt eval (one-time CUDA kernel/shader warmup); subsequent `2048`/`4096` runs measured `301.68` and `276.13 tok/s`.
  - Docker Desktop & WSL2 are not installed yet on this host (requires elevated admin `wsl --install` + reboot before Phase 2 container startup).
  - `D:\rag\storage\models\llm\Qwen3-4B-Q3_K_M.gguf` (`1.933 GiB`) is currently retained alongside Ollama's imported blob (`2.189 GiB` in `D:\rag\storage\models\ollama`) for reproducibility; it can be removed later if extra `D:` space is needed.
