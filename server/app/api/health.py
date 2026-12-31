from __future__ import annotations

import httpx
from fastapi import APIRouter

from app.core.config import get_settings
from app.core.database import check_postgres_health
from app.core.gpu_manager import get_gpu_manager
from app.core.redis_client import check_redis_health
from app.core.storage_diagnostic import run_storage_diagnostic
from app.schemas.health import ComponentHealth, HealthSummaryResponse

router = APIRouter(prefix="/health", tags=["Health"])


def _check_qdrant() -> ComponentHealth:
    cfg = get_settings()
    url = f"http://{cfg.qdrant_host}:{cfg.qdrant_port}/healthz"
    try:
        with httpx.Client(timeout=2.5) as client:
            resp = client.get(url)
            ok = resp.status_code == 200
            return ComponentHealth(
                service="qdrant",
                status="ok" if ok else "degraded",
                detail=None if ok else f"HTTP {resp.status_code}",
                metadata={"url": url, "collection": cfg.qdrant_collection},
            )
    except Exception as exc:
        return ComponentHealth(service="qdrant", status="unavailable", detail=str(exc), metadata={"url": url})


def _check_ollama() -> tuple[ComponentHealth, ComponentHealth, ComponentHealth]:
    cfg = get_settings()
    base = cfg.ollama_base_url.rstrip("/")
    try:
        with httpx.Client(timeout=3.0) as client:
            resp = client.get(f"{base}/api/tags")
            resp.raise_for_status()
            models = resp.json().get("models", [])
    except Exception as exc:
        unavail = ComponentHealth(service="ollama", status="unavailable", detail=str(exc), metadata={"url": base})
        return (
            unavail,
            ComponentHealth(service="llm_model", status="unavailable", detail="Ollama unreachable", metadata={"model": cfg.llm_model}),
            ComponentHealth(service="embedding_model", status="unavailable", detail="Ollama unreachable", metadata={"model": cfg.embedding_model}),
        )

    names = [m.get("name", "") for m in models]
    base_names = {n.split(":")[0] for n in names}

    llm_ok = cfg.llm_model in names or cfg.llm_model in base_names
    emb_ok = cfg.embedding_model in names or cfg.embedding_model in base_names

    ollama_h = ComponentHealth(
        service="ollama",
        status="ok",
        metadata={"url": base, "installed_count": len(names), "installed_models": names},
    )
    llm_h = ComponentHealth(
        service="llm_model",
        status="ok" if llm_ok else "degraded",
        detail=None if llm_ok else f"Model '{cfg.llm_model}' not installed in Ollama",
        metadata={"model": cfg.llm_model, "context_size": cfg.llm_context_size, "gpu_policy": cfg.llm_gpu_policy},
    )
    emb_h = ComponentHealth(
        service="embedding_model",
        status="ok" if emb_ok else "degraded",
        detail=None if emb_ok else f"Model '{cfg.embedding_model}' not installed in Ollama",
        metadata={"model": cfg.embedding_model, "dimensions": cfg.embedding_dimensions},
    )
    return ollama_h, llm_h, emb_h


@router.get("", response_model=ComponentHealth)
def api_health() -> ComponentHealth:
    cfg = get_settings()
    return ComponentHealth(service="api", status="ok", metadata={"app": cfg.app_name, "env": cfg.app_env})


@router.get("/postgres", response_model=ComponentHealth)
def postgres_health() -> ComponentHealth:
    ok, err = check_postgres_health()
    return ComponentHealth(service="postgres", status="ok" if ok else "unavailable", detail=err)


@router.get("/redis", response_model=ComponentHealth)
def redis_health() -> ComponentHealth:
    ok, err = check_redis_health()
    return ComponentHealth(service="redis", status="ok" if ok else "unavailable", detail=err)


@router.get("/qdrant", response_model=ComponentHealth)
def qdrant_health() -> ComponentHealth:
    return _check_qdrant()


@router.get("/ollama", response_model=dict)
def ollama_health() -> dict:
    ollama_h, llm_h, emb_h = _check_ollama()
    gpu_mgr = get_gpu_manager()
    allocation = gpu_mgr.query_ollama_allocation() if ollama_h.status == "ok" else []
    return {
        "ollama": ollama_h.model_dump(),
        "llm_model": llm_h.model_dump(),
        "embedding_model": emb_h.model_dump(),
        "loaded_models": allocation,
    }


@router.get("/storage", response_model=dict)
def storage_health() -> dict:
    cfg = get_settings()
    return run_storage_diagnostic(cfg, strict=False)


@router.get("/gpu", response_model=dict)
def gpu_health() -> dict:
    gpu_mgr = get_gpu_manager()
    snap = gpu_mgr.query_gpu()
    return {
        "gpu": snap.to_dict(),
        "active_stage": gpu_mgr.active_stage,
        "loaded_ollama_models": gpu_mgr.query_ollama_allocation(),
    }


@router.get("/summary", response_model=HealthSummaryResponse)
def health_summary() -> HealthSummaryResponse:
    cfg = get_settings()
    pg_ok, pg_err = check_postgres_health()
    rd_ok, rd_err = check_redis_health()
    qd_h = _check_qdrant()
    ol_h, llm_h, emb_h = _check_ollama()
    diag = run_storage_diagnostic(cfg, strict=False)

    components = [
        ComponentHealth(service="api", status="ok"),
        ComponentHealth(service="postgres", status="ok" if pg_ok else "unavailable", detail=pg_err),
        ComponentHealth(service="redis", status="ok" if rd_ok else "unavailable", detail=rd_err),
        qd_h,
        ol_h,
        llm_h,
        emb_h,
    ]
    overall = "ok" if all(c.status == "ok" for c in components) and diag["all_paths_on_required_drive"] else "degraded"
    return HealthSummaryResponse(
        status=overall,
        app_name=cfg.app_name,
        app_env=cfg.app_env,
        components=components,
        storage_all_on_required_drive=diag["all_paths_on_required_drive"],
        storage_warning_count=diag["warning_count"],
    )
