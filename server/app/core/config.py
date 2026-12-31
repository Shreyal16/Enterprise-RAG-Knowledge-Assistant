from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: str = "development"
    app_name: str = "Enterprise AI Knowledge Assistant"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"

    # Security / Auth
    jwt_secret_key: str = "DEV_ONLY_REPLACE_IN_ENV_JWT_SECRET_KEY_64_BYTES"
    jwt_refresh_secret_key: str = "DEV_ONLY_REPLACE_IN_ENV_JWT_REFRESH_SECRET_KEY_64_BYTES"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 7
    cookie_secure: bool = False
    cookie_samesite: str = "lax"

    # D: Drive Runtime, Data & Storage Locations (Windows-Native Dev)
    storage_backend: str = "local"  # local | minio
    storage_require_drive: str = "D:"
    storage_strict_drive_check: bool = False
    runtime_root: str = "D:/rag/runtime"
    postgres_bin_dir: str = "D:/rag/runtime/postgres/bin"
    qdrant_bin_dir: str = "D:/rag/runtime/qdrant"
    data_root: str = "D:/rag/data"
    postgres_data_dir: str = "D:/rag/data/postgres"
    qdrant_data_dir: str = "D:/rag/data/qdrant"
    redis_data_dir: str = "D:/rag/data/redis"
    storage_root: str = "D:/rag/storage"
    documents_dir: str = "D:/rag/storage/documents"
    exports_dir: str = "D:/rag/storage/exports"
    logs_dir: str = "D:/rag/storage/logs"
    sample_docs_dir: str = "D:/rag/storage/sample_docs"
    temp_work_dir: str = "D:/rag/storage/tmp"

    # Model & Cache Directories
    models_root: str = "D:/rag/storage/models"
    ollama_models: str = "D:/rag/storage/models/ollama"
    llm_gguf_dir: str = "D:/rag/storage/models/llm"
    reranker_cache_dir: str = "D:/rag/storage/models/reranker"
    docling_models_dir: str = "D:/rag/storage/models/docling"
    rapidocr_models_dir: str = "D:/rag/storage/models/rapidocr"
    hf_home: str = "D:/rag/storage/cache/huggingface"
    huggingface_hub_cache: str = "D:/rag/storage/cache/huggingface/hub"
    sentence_transformers_home: str = "D:/rag/storage/cache/sentence_transformers"
    torch_home: str = "D:/rag/storage/cache/torch"
    pip_cache_dir: str = "D:/rag/storage/cache/pip"
    npm_config_cache: str = "D:/rag/storage/cache/npm"

    # Offline flags
    hf_hub_offline: int = 0
    transformers_offline: int = 0
    docling_enable_remote_services: bool = False
    docling_allow_external_plugins: bool = False
    anonymized_telemetry: bool = False

    # LLM (Ollama + Qwen3 4B Q3_K_M)
    llm_provider: str = "ollama"
    llm_model: str = "qwen3-4b-q3"
    ollama_base_url: str = "http://127.0.0.1:11434"
    llm_context_size: int = 2048
    llm_temperature: float = 0.2
    llm_num_parallel: int = 1
    llm_keep_alive: str = "5m"
    llm_request_timeout_seconds: int = 180
    llm_think_mode: str = "auto"  # auto | on | off
    llm_gpu_policy: str = "gpu_first_partial_offload"
    llm_min_free_vram_mib: int = 1200

    # Embeddings (Ollama + Nomic Embed Text)
    embedding_provider: str = "ollama"
    embedding_model: str = "nomic-embed-text"
    embedding_dimensions: int = 768
    embedding_batch_size: int = 8
    embedding_keep_alive: str = "0"
    embedding_query_prefix: str = "search_query: "
    embedding_document_prefix: str = "search_document: "

    # Reranker (Sentence Transformers CrossEncoder)
    reranker_provider: str = "sentence_transformers"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranker_device: str = "cuda"
    reranker_batch_size: int = 16
    reranker_min_free_vram_mib: int = 600
    reranker_unload_after_use: bool = True

    # Ingestion & OCR
    ocr_engine: str = "rapidocr"
    ocr_min_chars_per_page: int = 40
    max_upload_size_mb: int = 50
    allowed_extensions: str = ".pdf,.docx,.pptx,.txt,.md"

    # Chunking
    chunk_size_tokens: int = 450
    chunk_overlap_tokens: int = 60

    # Retrieval Hyperparameters
    dense_top_k: int = 20
    bm25_top_k: int = 20
    rrf_k: int = 60
    rerank_candidate_count: int = 25
    final_context_count: int = 5
    min_similarity_threshold: float = 0.25
    min_rerank_score_threshold: float = -2.0
    bm25_reconcile_interval_seconds: int = 30

    # Infrastructure
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_db: str = "enterprise_rag"
    postgres_user: str = "rag_user"
    postgres_password: str = "CHANGE_ME_LOCAL_PG_PASSWORD"
    database_url: str = Field(
        default="postgresql+psycopg://rag_user:CHANGE_ME_LOCAL_PG_PASSWORD@127.0.0.1:5432/enterprise_rag"
    )

    qdrant_host: str = "127.0.0.1"
    qdrant_port: int = 6333
    qdrant_collection: str = "enterprise_chunks"
    qdrant_api_key: str = ""

    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_broker_url: str = "redis://127.0.0.1:6379/1"
    celery_result_backend: str = "redis://127.0.0.1:6379/2"
    celery_worker_pool: str = "solo"

    # Optional MinIO
    minio_endpoint: str = "127.0.0.1:9000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "enterprise-rag"
    minio_secure: bool = False

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_extension_set(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_extensions.split(",") if e.strip()}

    def apply_storage_env_overrides(self) -> None:
        """Ensure Python ML/cache libraries always resolve caches onto D: drive."""
        env_pairs = {
            "STORAGE_REQUIRE_DRIVE": self.storage_require_drive,
            "STORAGE_ROOT": self.storage_root,
            "DOCUMENTS_DIR": self.documents_dir,
            "EXPORTS_DIR": self.exports_dir,
            "LOGS_DIR": self.logs_dir,
            "SAMPLE_DOCS_DIR": self.sample_docs_dir,
            "TEMP_WORK_DIR": self.temp_work_dir,
            "MODELS_ROOT": self.models_root,
            "OLLAMA_MODELS": self.ollama_models,
            "LLM_GGUF_DIR": self.llm_gguf_dir,
            "RERANKER_CACHE_DIR": self.reranker_cache_dir,
            "DOCLING_MODELS_DIR": self.docling_models_dir,
            "RAPIDOCR_MODELS_DIR": self.rapidocr_models_dir,
            "HF_HOME": self.hf_home,
            "HUGGINGFACE_HUB_CACHE": self.huggingface_hub_cache,
            "SENTENCE_TRANSFORMERS_HOME": self.sentence_transformers_home,
            "TORCH_HOME": self.torch_home,
            "PIP_CACHE_DIR": self.pip_cache_dir,
            "NPM_CONFIG_CACHE": self.npm_config_cache,
            "ANONYMIZED_TELEMETRY": "false",
        }
        for key, value in env_pairs.items():
            os.environ.setdefault(key, str(value))

        # Ensure essential runtime directories exist (skip if drive missing in tests)
        for directory in (
            self.documents_dir,
            self.exports_dir,
            self.logs_dir,
            self.temp_work_dir,
        ):
            try:
                Path(directory).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.apply_storage_env_overrides()
    return settings
