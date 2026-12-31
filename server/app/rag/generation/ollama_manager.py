from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.gpu_manager import get_gpu_manager, is_oom_error

logger = logging.getLogger(__name__)


class OllamaModelManager:
    """Local-only Ollama model manager for Qwen3 4B Q3_K_M.

    - Strictly targets local 127.0.0.1 Ollama HTTP API (never exposed to browser).
    - Never silently falls back to cloud or CPU-only; records actual GPU/CPU split.
    - Handles OOM errors by unloading idle models and retrying once with reduced context.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.base_url = self.settings.ollama_base_url.rstrip("/")
        self.model = self.settings.llm_model

    def is_available(self) -> tuple[bool, str | None]:
        try:
            with httpx.Client(timeout=4.0) as client:
                resp = client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                names = [m.get("name", "") for m in resp.json().get("models", [])]
            base_names = {n.split(":")[0] for n in names}
            if self.model in names or self.model in base_names:
                return True, None
            return False, f"Model '{self.model}' not installed in local Ollama."
        except Exception as exc:
            return False, f"Local Ollama unreachable: {exc}"

    def _resolve_think(self, explicit: bool | None) -> bool:
        if explicit is not None:
            return explicit
        mode = self.settings.llm_think_mode.lower().strip()
        return mode == "on"

    def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        num_ctx: int | None = None,
        temperature: float | None = None,
        max_tokens: int = 512,
        think: bool | None = None,
    ) -> dict[str, Any]:
        ctx = num_ctx or self.settings.llm_context_size
        temp = self.settings.llm_temperature if temperature is None else temperature
        think_flag = self._resolve_think(think)
        gpu_mgr = get_gpu_manager()

        payload = {
            "model": self.model,
            "system": system_prompt,
            "prompt": user_prompt,
            "stream": False,
            "think": think_flag,
            "keep_alive": self.settings.llm_keep_alive,
            "options": {
                "num_ctx": ctx,
                "temperature": temp,
                "num_predict": max_tokens,
            },
        }

        t0 = time.perf_counter()
        with gpu_mgr.acquire("llm_generation"):
            try:
                with httpx.Client(timeout=float(self.settings.llm_request_timeout_seconds)) as client:
                    resp = client.post(f"{self.base_url}/api/generate", json=payload)
                    resp.raise_for_status()
                    data = resp.json()
            except Exception as exc:
                if is_oom_error(exc) and ctx > 1024:
                    reduced_ctx = 1024
                    logger.warning(
                        "OOM during generation with num_ctx=%d; retrying with num_ctx=%d",
                        ctx,
                        reduced_ctx,
                    )
                    gpu_mgr.unload_ollama_model(self.settings.embedding_model)
                    payload["options"]["num_ctx"] = reduced_ctx
                    ctx = reduced_ctx
                    with httpx.Client(timeout=float(self.settings.llm_request_timeout_seconds)) as client:
                        resp = client.post(f"{self.base_url}/api/generate", json=payload)
                        resp.raise_for_status()
                        data = resp.json()
                else:
                    raise
            alloc = gpu_mgr.query_ollama_allocation()

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        eval_count = int(data.get("eval_count") or 0)
        eval_s = (data.get("eval_duration") or 0) / 1e9
        tok_s = round(eval_count / eval_s, 2) if eval_s > 0 else None
        model_alloc = next((a for a in alloc if a["name"].startswith(self.model)), None)

        return {
            "text": (data.get("response") or "").strip(),
            "model": self.model,
            "num_ctx": ctx,
            "think": think_flag,
            "eval_tokens": eval_count,
            "eval_tok_per_s": tok_s,
            "load_time_s": round((data.get("load_duration") or 0) / 1e9, 3),
            "latency_ms": elapsed_ms,
            "allocation": model_alloc,
        }

    def stream_generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        num_ctx: int | None = None,
        temperature: float | None = None,
        max_tokens: int = 600,
        think: bool | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yields {'type': 'token', 'text': ...} and final {'type': 'meta', ...}."""
        ctx = num_ctx or self.settings.llm_context_size
        temp = self.settings.llm_temperature if temperature is None else temperature
        think_flag = self._resolve_think(think)
        gpu_mgr = get_gpu_manager()

        payload = {
            "model": self.model,
            "system": system_prompt,
            "prompt": user_prompt,
            "stream": True,
            "think": think_flag,
            "keep_alive": self.settings.llm_keep_alive,
            "options": {
                "num_ctx": ctx,
                "temperature": temp,
                "num_predict": max_tokens,
            },
        }

        t0 = time.perf_counter()
        final_stats: dict[str, Any] = {}
        yielded_any = False
        with gpu_mgr.acquire("llm_generation_stream"):
            try:
                with httpx.Client(timeout=float(self.settings.llm_request_timeout_seconds)) as client:
                    with client.stream("POST", f"{self.base_url}/api/generate", json=payload) as resp:
                        resp.raise_for_status()
                        for line in resp.iter_lines():
                            if not line:
                                continue
                            chunk = json.loads(line)
                            token_text = chunk.get("response") or ""
                            if token_text:
                                yielded_any = True
                                yield {"type": "token", "text": token_text}
                            if chunk.get("done"):
                                final_stats = chunk
                                break
            except Exception as exc:
                if not yielded_any and is_oom_error(exc) and ctx > 1024:
                    reduced_ctx = 1024
                    logger.warning(
                        "OOM during streaming generation with num_ctx=%d; retrying with num_ctx=%d",
                        ctx,
                        reduced_ctx,
                    )
                    gpu_mgr.unload_ollama_model(self.settings.embedding_model)
                    payload["options"]["num_ctx"] = reduced_ctx
                    ctx = reduced_ctx
                    with httpx.Client(timeout=float(self.settings.llm_request_timeout_seconds)) as client:
                        with client.stream("POST", f"{self.base_url}/api/generate", json=payload) as resp:
                            resp.raise_for_status()
                            for line in resp.iter_lines():
                                if not line:
                                    continue
                                chunk = json.loads(line)
                                token_text = chunk.get("response") or ""
                                if token_text:
                                    yielded_any = True
                                    yield {"type": "token", "text": token_text}
                                if chunk.get("done"):
                                    final_stats = chunk
                                    break
                else:
                    raise
            alloc = gpu_mgr.query_ollama_allocation()

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        eval_count = int(final_stats.get("eval_count") or 0)
        eval_s = (final_stats.get("eval_duration") or 0) / 1e9
        tok_s = round(eval_count / eval_s, 2) if eval_s > 0 else None
        model_alloc = next((a for a in alloc if a["name"].startswith(self.model)), None)
        yield {
            "type": "meta",
            "model": self.model,
            "num_ctx": ctx,
            "think": think_flag,
            "eval_tokens": eval_count,
            "eval_tok_per_s": tok_s,
            "load_time_s": round((final_stats.get("load_duration") or 0) / 1e9, 3),
            "latency_ms": elapsed_ms,
            "allocation": model_alloc,
        }


def get_model_manager(settings: Settings | None = None) -> OllamaModelManager:
    return OllamaModelManager(settings)
