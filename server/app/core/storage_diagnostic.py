from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from app.core.config import REPO_ROOT, Settings

logger = logging.getLogger(__name__)


def _load_diagnostic_module():
    scripts_dir = REPO_ROOT / "infrastructure" / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import storage_diagnostic as sd  # type: ignore

    return sd


def run_storage_diagnostic(settings: Settings, strict: bool | None = None) -> dict[str, Any]:
    """Collect and log resolved storage locations (verifying D: drive mandate)."""
    settings.apply_storage_env_overrides()
    sd = _load_diagnostic_module()
    enforce = settings.storage_strict_drive_check if strict is None else strict
    diag = sd.collect_storage_diagnostic(strict=False)

    logger.info(
        "Startup storage diagnostic completed",
        extra={
            "extra_fields": {
                "required_drive": diag["required_drive"],
                "all_paths_on_required_drive": diag["all_paths_on_required_drive"],
                "warning_count": diag["warning_count"],
                "ollama_models": next(
                    (p["resolved_path"] for p in diag["paths"] if p["key"] == "OLLAMA_MODELS"),
                    None,
                ),
                "documents_dir": next(
                    (p["resolved_path"] for p in diag["paths"] if p["key"] == "DOCUMENTS_DIR"),
                    None,
                ),
                "logs_dir": next(
                    (p["resolved_path"] for p in diag["paths"] if p["key"] == "LOGS_DIR"),
                    None,
                ),
                "exports_dir": next(
                    (p["resolved_path"] for p in diag["paths"] if p["key"] == "EXPORTS_DIR"),
                    None,
                ),
                "hf_home": next(
                    (p["resolved_path"] for p in diag["paths"] if p["key"] == "HF_HOME"),
                    None,
                ),
                "d_free_gib": diag["drives"].get("D:", {}).get("free_gib"),
                "c_free_gib": diag["drives"].get("C:", {}).get("free_gib"),
                "docker_wsl_status": diag["docker_wsl"].get("status"),
            }
        },
    )

    for warning in diag["warnings"]:
        logger.warning("Storage diagnostic warning: %s", warning)

    if enforce and not diag["all_paths_on_required_drive"]:
        raise RuntimeError(
            f"Storage drive check failed: expected all paths on {diag['required_drive']}. "
            f"Warnings: {diag['warnings']}"
        )

    return diag
