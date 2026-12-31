from __future__ import annotations

import logging
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

import httpx

from app.core.config import Settings, get_settings
from app.core.redis_client import get_redis_client

logger = logging.getLogger(__name__)

GPU_LOCK_KEY = "rag:gpu:exclusive_lock"


@dataclass
class GpuSnapshot:
    available: bool
    name: str | None = None
    memory_total_mib: int | None = None
    memory_used_mib: int | None = None
    memory_free_mib: int | None = None
    utilization_gpu_pct: int | None = None
    temperature_c: int | None = None
    driver_version: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "name": self.name,
            "memory_total_mib": self.memory_total_mib,
            "memory_used_mib": self.memory_used_mib,
            "memory_free_mib": self.memory_free_mib,
            "utilization_gpu_pct": self.utilization_gpu_pct,
            "temperature_c": self.temperature_c,
            "driver_version": self.driver_version,
            "error": self.error,
        }


def is_oom_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "out of memory",
            "cuda oom",
            "cublas_status_alloc_failed",
            "insufficient memory",
            "not enough memory",
            "failed to allocate",
        )
    )


def parse_ollama_ps_models(api_payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute exact GPU/CPU allocation percentages from Ollama /api/ps response."""
    models: list[dict[str, Any]] = []
    for m in api_payload.get("models", []):
        size = int(m.get("size") or 0)
        size_vram = int(m.get("size_vram") or 0)
        gpu_pct = round((size_vram / size) * 100.0, 1) if size > 0 else 0.0
        cpu_pct = round(100.0 - gpu_pct, 1) if size > 0 else 0.0
        partial_offload = 0.0 < gpu_pct < 99.5
        cpu_only = size > 0 and gpu_pct == 0.0
        models.append(
            {
                "name": m.get("name"),
                "size_mib": round(size / (1024**2), 1),
                "size_vram_mib": round(size_vram / (1024**2), 1),
                "gpu_pct": gpu_pct,
                "cpu_pct": cpu_pct,
                "partial_cpu_offload": partial_offload,
                "cpu_only": cpu_only,
                "context_length": m.get("context_length"),
                "quantization_level": (m.get("details") or {}).get("quantization_level"),
                "expires_at": m.get("expires_at"),
            }
        )
    return models


class SharedGpuResourceManager:
    """Coordinates sequential GPU execution across embeddings, reranking, and LLM inference.

    Enforces your GPU policy:
    - Never stack multiple heavy models in the RTX 3050 4GB VRAM simultaneously.
    - Prefer GPU-first execution with transparent, explicitly logged partial CPU offloading.
    - Never silently fall back to CPU-only inference.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._thread_lock = threading.RLock()
        self._active_stage: str | None = None

    @property
    def active_stage(self) -> str | None:
        return self._active_stage

    def query_gpu(self) -> GpuSnapshot:
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return GpuSnapshot(available=False, error=proc.stderr.strip() or f"exit={proc.returncode}")
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) < 7:
                return GpuSnapshot(available=False, error=f"Unexpected nvidia-smi output: {proc.stdout}")
            return GpuSnapshot(
                available=True,
                name=parts[0],
                memory_total_mib=int(parts[1]),
                memory_used_mib=int(parts[2]),
                memory_free_mib=int(parts[3]),
                utilization_gpu_pct=int(parts[4]),
                temperature_c=int(parts[5]),
                driver_version=parts[6],
            )
        except Exception as exc:
            return GpuSnapshot(available=False, error=str(exc))

    def query_ollama_allocation(self) -> list[dict[str, Any]]:
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.get(f"{self.settings.ollama_base_url.rstrip('/')}/api/ps")
                resp.raise_for_status()
                models = parse_ollama_ps_models(resp.json())
            for m in models:
                if m["cpu_only"]:
                    logger.warning(
                        "Ollama model %s is running CPU-ONLY (0%% GPU / 100%% CPU).",
                        m["name"],
                        extra={"extra_fields": m},
                    )
                elif m["partial_cpu_offload"]:
                    logger.warning(
                        "Ollama model %s using partial CPU offload: %.1f%% GPU / %.1f%% CPU (%.1f MiB VRAM / %.1f MiB total).",
                        m["name"],
                        m["gpu_pct"],
                        m["cpu_pct"],
                        m["size_vram_mib"],
                        m["size_mib"],
                        extra={"extra_fields": m},
                    )
                else:
                    logger.info(
                        "Ollama model %s allocation: %.1f%% GPU / %.1f%% CPU (%.1f MiB VRAM).",
                        m["name"],
                        m["gpu_pct"],
                        m["cpu_pct"],
                        m["size_vram_mib"],
                        extra={"extra_fields": m},
                    )
            return models
        except Exception as exc:
            logger.debug("Could not query Ollama /api/ps: %s", exc)
            return []

    def unload_ollama_model(self, model_name: str) -> bool:
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    f"{self.settings.ollama_base_url.rstrip('/')}/api/generate",
                    json={"model": model_name, "prompt": "", "keep_alive": 0},
                )
                resp.raise_for_status()
            logger.info("Requested Ollama unload for model=%s", model_name)
            return True
        except Exception as exc:
            logger.warning("Failed to unload Ollama model=%s: %s", model_name, exc)
            return False

    def choose_reranker_device(self, preferred: str | None = None) -> tuple[str, str]:
        """Decide reranker device transparently; never silently fall back to CPU."""
        target = (preferred or self.settings.reranker_device).lower()
        if target == "cpu":
            return "cpu", "Configured RERANKER_DEVICE=cpu"
        snap = self.query_gpu()
        if not snap.available:
            reason = f"GPU unavailable ({snap.error}); falling back to CPU for reranker"
            logger.warning(reason)
            return "cpu", reason
        free_mib = snap.memory_free_mib or 0
        if free_mib < self.settings.reranker_min_free_vram_mib:
            reason = (
                f"Free VRAM ({free_mib} MiB) below RERANKER_MIN_FREE_VRAM_MIB "
                f"({self.settings.reranker_min_free_vram_mib} MiB); falling back to CPU for reranker"
            )
            logger.warning(reason)
            return "cpu", reason
        reason = f"Using CUDA for reranker (free VRAM={free_mib} MiB)"
        logger.info(reason)
        return "cuda", reason

    @contextmanager
    def acquire(self, stage: str, timeout_seconds: int = 120) -> Iterator[GpuSnapshot]:
        """Acquire exclusive in-process + cross-process (Redis) GPU lock for a stage."""
        redis_lock = None
        acquired_redis = False
        try:
            client = get_redis_client()
            redis_lock = client.lock(GPU_LOCK_KEY, timeout=timeout_seconds, blocking_timeout=timeout_seconds)
            acquired_redis = bool(redis_lock.acquire(blocking=True))
            if not acquired_redis:
                raise TimeoutError(f"Timed out waiting for shared GPU lock for stage={stage}")
        except TimeoutError:
            raise
        except Exception as exc:
            logger.warning("Redis GPU lock unavailable (falling back to in-process lock): %s", exc)
            redis_lock = None

        t0 = time.perf_counter()
        with self._thread_lock:
            self._active_stage = stage
            snap = self.query_gpu()
            logger.info(
                "Acquired GPU stage=%s",
                stage,
                extra={"extra_fields": {"stage": stage, "gpu": snap.to_dict()}},
            )
            try:
                yield snap
            finally:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                self._active_stage = None
                logger.info(
                    "Released GPU stage=%s duration_ms=%s",
                    stage,
                    elapsed_ms,
                    extra={"extra_fields": {"stage": stage, "duration_ms": elapsed_ms}},
                )
                if acquired_redis and redis_lock is not None:
                    try:
                        redis_lock.release()
                    except Exception:
                        pass


_gpu_manager: SharedGpuResourceManager | None = None


def get_gpu_manager() -> SharedGpuResourceManager:
    global _gpu_manager
    if _gpu_manager is None:
        _gpu_manager = SharedGpuResourceManager()
    return _gpu_manager
