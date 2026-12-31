from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.database import Base
from app.core.gpu_manager import is_oom_error, parse_ollama_ps_models
from app.core.storage import LocalFilesystemStorage, build_storage_key
from app.core.storage_diagnostic import run_storage_diagnostic
import app.models  # noqa: F401
from app.models.workspace import Workspace, WorkspaceIndexState


def test_settings_default_to_d_drive():
    s = Settings(_env_file=None)
    assert s.storage_root.upper().startswith("D:")
    assert s.ollama_models.upper().startswith("D:")
    assert s.documents_dir.upper().startswith("D:")
    assert s.hf_home.upper().startswith("D:")
    assert s.logs_dir.upper().startswith("D:")
    assert s.exports_dir.upper().startswith("D:")
    assert s.llm_model == "qwen3-4b-q3"
    assert s.embedding_model == "nomic-embed-text"
    assert s.docling_enable_remote_services is False


def test_local_storage_roundtrip_and_traversal_block(tmp_path: Path):
    store = LocalFilesystemStorage(tmp_path)
    key = build_storage_key("ws-1", "doc-1", 1, ".pdf")
    size = store.save_bytes(key, b"%PDF-1.4 test")
    assert size == 13
    assert store.exists(key) is True
    assert store.read_bytes(key) == b"%PDF-1.4 test"
    assert store.delete(key) is True
    assert store.exists(key) is False

    with pytest.raises(ValueError):
        store.save_bytes("../../escape.txt", b"bad")

    with pytest.raises(ValueError):
        store.read_bytes("C:/Windows/win.ini")


def test_parse_ollama_ps_partial_offload():
    payload = {
        "models": [
            {
                "name": "qwen3-4b-q3",
                "size": 2500 * 1024**2,
                "size_vram": 1800 * 1024**2,
                "context_length": 2048,
                "details": {"quantization_level": "Q3_K_M"},
            },
            {
                "name": "cpu-only-test",
                "size": 1000 * 1024**2,
                "size_vram": 0,
                "context_length": 1024,
                "details": {"quantization_level": "Q3_K_M"},
            },
        ]
    }
    parsed = parse_ollama_ps_models(payload)
    assert len(parsed) == 2
    assert parsed[0]["gpu_pct"] == 72.0
    assert parsed[0]["cpu_pct"] == 28.0
    assert parsed[0]["partial_cpu_offload"] is True
    assert parsed[0]["cpu_only"] is False
    assert parsed[1]["cpu_only"] is True


def test_oom_error_detection():
    assert is_oom_error(RuntimeError("CUDA out of memory. Tried to allocate 512 MiB"))
    assert is_oom_error(RuntimeError("CUBLAS_STATUS_ALLOC_FAILED"))
    assert not is_oom_error(ValueError("Invalid JSON"))


def test_storage_diagnostic_reports_d_drive():
    s = Settings(_env_file=None)
    diag = run_storage_diagnostic(s, strict=False)
    assert diag["required_drive"] == "D:"
    assert diag["all_paths_on_required_drive"] is True
    keys = {p["key"] for p in diag["paths"]}
    assert "OLLAMA_MODELS" in keys
    assert "HF_HOME" in keys
    assert "DOCUMENTS_DIR" in keys


def test_orm_schema_and_workspace_index_state_sqlite():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    tables = set(inspect(engine).get_table_names())
    expected = {
        "users",
        "refresh_tokens",
        "workspaces",
        "workspace_memberships",
        "workspace_index_state",
        "documents",
        "document_versions",
        "document_chunks",
        "ingestion_jobs",
        "conversations",
        "chat_messages",
        "feedback",
        "evaluation_datasets",
        "evaluation_runs",
        "audit_events",
    }
    assert expected.issubset(tables)

    Session = sessionmaker(bind=engine)
    with Session() as db:
        ws = Workspace(id=uuid.uuid4(), name="HR", slug="hr")
        state = WorkspaceIndexState(workspace_id=ws.id, index_generation=0, chunk_count=0)
        db.add_all([ws, state])
        db.commit()

        loaded = db.get(WorkspaceIndexState, ws.id)
        assert loaded is not None
        assert loaded.index_generation == 0
        loaded.index_generation += 1
        loaded.chunk_count = 3
        db.commit()

        assert db.get(WorkspaceIndexState, ws.id).index_generation == 1
