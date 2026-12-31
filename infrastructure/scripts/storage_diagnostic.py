#!/usr/bin/env python3
"""Startup Storage Diagnostic — verifies all persistent data, model weights,
caches, uploads, exports, and logs resolve to the required drive (D:).

Can be run standalone from CLI or imported by FastAPI/Celery at startup.
Zero third-party dependencies (Python stdlib only).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_STORAGE_ROOT = Path("D:/rag/storage")
REQUIRED_DRIVE = os.environ.get("STORAGE_REQUIRE_DRIVE", "D:").upper().rstrip("\\/")

TRACKED_PATHS = [
    ("RUNTIME_ROOT", "D:/rag/runtime"),
    ("POSTGRES_BIN_DIR", "D:/rag/runtime/postgres/bin"),
    ("QDRANT_BIN_DIR", "D:/rag/runtime/qdrant"),
    ("DATA_ROOT", "D:/rag/data"),
    ("POSTGRES_DATA_DIR", "D:/rag/data/postgres"),
    ("QDRANT_DATA_DIR", "D:/rag/data/qdrant"),
    ("REDIS_DATA_DIR", "D:/rag/data/redis"),
    ("STORAGE_ROOT", "D:/rag/storage"),
    ("DOCUMENTS_DIR", "D:/rag/storage/documents"),
    ("EXPORTS_DIR", "D:/rag/storage/exports"),
    ("LOGS_DIR", "D:/rag/storage/logs"),
    ("SAMPLE_DOCS_DIR", "D:/rag/storage/sample_docs"),
    ("TEMP_WORK_DIR", "D:/rag/storage/tmp"),
    ("MODELS_ROOT", "D:/rag/storage/models"),
    ("OLLAMA_MODELS", "D:/rag/storage/models/ollama"),
    ("LLM_GGUF_DIR", "D:/rag/storage/models/llm"),
    ("RERANKER_CACHE_DIR", "D:/rag/storage/models/reranker"),
    ("DOCLING_MODELS_DIR", "D:/rag/storage/models/docling"),
    ("RAPIDOCR_MODELS_DIR", "D:/rag/storage/models/rapidocr"),
    ("HF_HOME", "D:/rag/storage/cache/huggingface"),
    ("HUGGINGFACE_HUB_CACHE", "D:/rag/storage/cache/huggingface/hub"),
    ("SENTENCE_TRANSFORMERS_HOME", "D:/rag/storage/cache/sentence_transformers"),
    ("TORCH_HOME", "D:/rag/storage/cache/torch"),
    ("PIP_CACHE_DIR", "D:/rag/storage/cache/pip"),
    ("NPM_CONFIG_CACHE", "D:/rag/storage/cache/npm"),
]


def _read_windows_registry_env(name: str, scope: str = "user") -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        if scope == "user":
            root, subkey = winreg.HKEY_CURRENT_USER, r"Environment"
        else:
            root, subkey = (
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            )
        with winreg.OpenKey(root, subkey) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val)
    except Exception:
        return None


def _disk_usage(drive: str) -> dict[str, Any]:
    target = f"{drive}\\" if os.name == "nt" and not drive.endswith(("\\", "/")) else drive
    try:
        usage = shutil.disk_usage(target)
        return {
            "drive": drive,
            "accessible": True,
            "total_gib": round(usage.total / (1024**3), 2),
            "used_gib": round(usage.used / (1024**3), 2),
            "free_gib": round(usage.free / (1024**3), 2),
        }
    except Exception as exc:
        return {
            "drive": drive,
            "accessible": False,
            "error": str(exc),
        }


def _check_docker_wsl_data_folder() -> dict[str, Any]:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return {"detected": False, "status": "unknown", "detail": "APPDATA env var not set"}
    for name in ("settings-store.json", "settings.json"):
        candidate = Path(appdata) / "Docker" / name
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                folder = data.get("DataFolder")
                if folder:
                    on_required = str(folder).upper().startswith(REQUIRED_DRIVE)
                    return {
                        "detected": True,
                        "settings_file": str(candidate),
                        "data_folder": str(folder),
                        "on_required_drive": on_required,
                        "status": "ok" if on_required else "warning",
                    }
                return {
                    "detected": True,
                    "settings_file": str(candidate),
                    "data_folder": None,
                    "on_required_drive": None,
                    "status": "warning",
                    "detail": "DataFolder not explicitly set in Docker settings; verify it points to D:\\docker\\wsl",
                }
            except Exception as exc:
                return {
                    "detected": True,
                    "settings_file": str(candidate),
                    "status": "error",
                    "detail": str(exc),
                }
    return {
        "detected": False,
        "status": "optional",
        "detail": "Not required for Windows-native local development (Docker Compose is optional for Linux/cloud prod).",
    }


def collect_storage_diagnostic(strict: bool = False) -> dict[str, Any]:
    required_drive = os.environ.get("STORAGE_REQUIRE_DRIVE", REQUIRED_DRIVE).upper().rstrip("\\/")
    warnings: list[str] = []
    entries: list[dict[str, Any]] = []

    for env_key, default_val in TRACKED_PATHS:
        raw_val = os.environ.get(env_key)
        source = "env" if raw_val else "default"
        effective = raw_val if raw_val else default_val
        resolved = str(Path(effective).resolve())
        drive = os.path.splitdrive(resolved)[0].upper()
        on_required = drive == required_drive if required_drive else True
        exists = Path(resolved).exists()

        entry: dict[str, Any] = {
            "key": env_key,
            "source": source,
            "resolved_path": resolved,
            "drive": drive,
            "on_required_drive": on_required,
            "exists": exists,
        }

        if env_key == "OLLAMA_MODELS":
            reg_user = _read_windows_registry_env("OLLAMA_MODELS", "user")
            reg_machine = _read_windows_registry_env("OLLAMA_MODELS", "machine")
            entry["registry_user"] = reg_user
            entry["registry_machine"] = reg_machine
            if not raw_val and not reg_user and not reg_machine:
                warnings.append(
                    "OLLAMA_MODELS is not set in process env or Windows registry — Ollama may default to C:\\Users\\<user>\\.ollama\\models!"
                )
            elif reg_user and not reg_user.upper().startswith(required_drive):
                warnings.append(
                    f"Windows User OLLAMA_MODELS points to {reg_user} (expected {required_drive})."
                )

        if not on_required:
            warnings.append(
                f"{env_key} resolves to {resolved} (drive {drive}), violating required drive {required_drive}."
            )

        entries.append(entry)

    docker_info = _check_docker_wsl_data_folder()
    if docker_info.get("status") == "warning":
        warnings.append(
            docker_info.get("detail")
            or f"Docker Desktop DataFolder ({docker_info.get('data_folder')}) is not on {required_drive}."
        )

    drives = {}
    for d in ("C:", "D:"):
        drives[d] = _disk_usage(d)

    all_on_required = all(e["on_required_drive"] for e in entries)
    result = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "required_drive": required_drive,
        "all_paths_on_required_drive": all_on_required,
        "warning_count": len(warnings),
        "warnings": warnings,
        "paths": entries,
        "drives": drives,
        "docker_wsl": docker_info,
    }

    if strict and not all_on_required:
        raise RuntimeError(
            f"Storage drive check failed: one or more paths are not on {required_drive}. Warnings: {warnings}"
        )

    return result


def format_report(diag: dict[str, Any]) -> str:
    lines = [
        f"Storage Diagnostic ({diag['timestamp_utc']})",
        f"Required drive: {diag['required_drive']} | All resolved paths on {diag['required_drive']}: {diag['all_paths_on_required_drive']}",
        "",
        "Resolved Locations:",
    ]
    for e in diag["paths"]:
        flag = "OK" if e["on_required_drive"] else "WARN"
        exists = "exists" if e["exists"] else "missing"
        lines.append(f"  [{flag}] {e['key']:<28} {e['resolved_path']} ({e['source']}, {exists})")
        if e["key"] == "OLLAMA_MODELS":
            lines.append(
                f"       registry(user)={e.get('registry_user')!r} registry(machine)={e.get('registry_machine')!r}"
            )

    lines.append("")
    lines.append("Disk Usage:")
    for d, info in diag["drives"].items():
        if info.get("accessible"):
            lines.append(
                f"  {d} free={info['free_gib']} GiB / used={info['used_gib']} GiB / total={info['total_gib']} GiB"
            )
        else:
            lines.append(f"  {d} inaccessible ({info.get('error')})")

    lines.append("")
    dw = diag["docker_wsl"]
    lines.append(f"Docker WSL2 DataFolder: status={dw.get('status')} data_folder={dw.get('data_folder')} {dw.get('detail', '')}")

    if diag["warnings"]:
        lines.append("")
        lines.append("Warnings:")
        for w in diag["warnings"]:
            lines.append(f"  - {w}")
    return "\n".join(lines)


def main() -> int:
    as_json = "--json" in sys.argv
    strict = "--strict" in sys.argv
    diag = collect_storage_diagnostic(strict=False)
    if as_json:
        print(json.dumps(diag, indent=2))
    else:
        print(format_report(diag))
    if strict and not diag["all_paths_on_required_drive"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
