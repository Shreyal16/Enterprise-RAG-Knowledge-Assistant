from __future__ import annotations

import abc
import logging
import time

import httpx

from app.core.config import Settings, get_settings
from app.core.gpu_manager import get_gpu_manager

logger = logging.getLogger(__name__)


class EmbeddingProvider(abc.ABC):
    model_name: str
    dimensions: int

    @abc.abstractmethod
    def embed_documents(self, texts: list[str], *, keep_alive: str | None = None) -> list[list[float]]:
        raise NotImplementedError

    @abc.abstractmethod
    def embed_query(self, text: str) -> list[float]:
        raise NotImplementedError


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Local Ollama embedding provider (nomic-embed-text with required task prefixes)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.model_name = self.settings.embedding_model
        self.dimensions = self.settings.embedding_dimensions
        self.base_url = self.settings.ollama_base_url.rstrip("/")
        self.doc_prefix = self.settings.embedding_document_prefix
        self.query_prefix = self.settings.embedding_query_prefix
        self.batch_size = max(1, self.settings.embedding_batch_size)

    def _normalize(self, text: str) -> str:
        return " ".join(text.replace("\x00", " ").split()).strip()

    def _call_embed_batch(self, inputs: list[str], keep_alive: str | int) -> list[list[float]]:
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                with httpx.Client(timeout=120.0) as client:
                    resp = client.post(
                        f"{self.base_url}/api/embed",
                        json={
                            "model": self.model_name,
                            "input": inputs,
                            "keep_alive": keep_alive,
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                vectors = data.get("embeddings") or []
                if len(vectors) != len(inputs):
                    raise RuntimeError(
                        f"Embedding count mismatch: expected {len(inputs)}, got {len(vectors)}"
                    )
                for vec in vectors:
                    if len(vec) != self.dimensions:
                        raise ValueError(
                            f"Embedding dimension mismatch for model={self.model_name}: "
                            f"expected {self.dimensions}, got {len(vec)}"
                        )
                return vectors
            except ValueError:
                raise
            except Exception as exc:
                last_err = exc
                logger.warning("Ollama embed attempt %d/3 failed: %s", attempt, exc)
                if attempt < 3:
                    time.sleep(1.0 * attempt)
        raise RuntimeError(f"Local embedding generation failed after 3 attempts: {last_err}")

    def embed_documents(self, texts: list[str], *, keep_alive: str | None = None) -> list[list[float]]:
        if not texts:
            return []
        prepared = [f"{self.doc_prefix}{self._normalize(t)}" for t in texts]
        ka_mid: str | int = keep_alive if keep_alive is not None else "30s"
        ka_final: str | int = (
            int(self.settings.embedding_keep_alive)
            if str(self.settings.embedding_keep_alive).isdigit()
            else self.settings.embedding_keep_alive
        )

        gpu_mgr = get_gpu_manager()
        all_vectors: list[list[float]] = []
        with gpu_mgr.acquire("embedding_documents"):
            total = len(prepared)
            for start in range(0, total, self.batch_size):
                batch = prepared[start : start + self.batch_size]
                is_last = start + self.batch_size >= total
                all_vectors.extend(self._call_embed_batch(batch, ka_final if is_last else ka_mid))
        return all_vectors

    def embed_query(self, text: str) -> list[float]:
        cleaned = self._normalize(text)
        if not cleaned:
            raise ValueError("Query text cannot be empty for embedding.")
        ka_final: str | int = (
            int(self.settings.embedding_keep_alive)
            if str(self.settings.embedding_keep_alive).isdigit()
            else self.settings.embedding_keep_alive
        )
        gpu_mgr = get_gpu_manager()
        with gpu_mgr.acquire("embedding_query"):
            return self._call_embed_batch([f"{self.query_prefix}{cleaned}"], ka_final)[0]


def get_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    return OllamaEmbeddingProvider(settings)
