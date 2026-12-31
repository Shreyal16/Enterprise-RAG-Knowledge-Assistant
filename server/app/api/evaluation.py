from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_membership, require_workspace_role
from app.core.database import get_db
from app.evaluation.evaluator import evaluate_dataset, get_evaluation_capabilities
from app.evaluation.sample_corpus import seed_sample_corpus_and_dataset
from app.models.evaluation import EvaluationDataset, EvaluationRun
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.repositories.audit_repo import record_audit_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/evaluation", tags=["RAG Evaluation"])


class EvalItemSchema(BaseModel):
    category: str = Field(default="simple_factual", max_length=60)
    question: str = Field(min_length=1, max_length=1000)
    expected_documents: list[str] = Field(default_factory=list)
    expected_facts: list[str] = Field(default_factory=list)
    reference_answer: str | None = Field(default=None, max_length=2000)
    expected_unanswerable: bool = False


class DatasetCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    items: list[EvalItemSchema] = Field(min_length=1, max_length=100)


class RunEvalRequest(BaseModel):
    dataset_id: uuid.UUID
    label: str | None = Field(default=None, max_length=120)
    rerank_enabled: bool = True
    use_llm_judge: bool = True
    dense_top_k: int = Field(default=20, ge=1, le=100)
    bm25_top_k: int = Field(default=20, ge=1, le=100)
    final_context_count: int = Field(default=5, ge=1, le=15)
    reasoning_mode: Literal["auto", "multi", "single"] = "auto"


def _serialize_dataset(ds: EvaluationDataset, include_items: bool = False) -> dict[str, Any]:
    out = {
        "id": str(ds.id),
        "workspace_id": str(ds.workspace_id),
        "name": ds.name,
        "description": ds.description,
        "item_count": len(ds.items_json or []),
        "created_at": ds.created_at.isoformat(),
    }
    if include_items:
        out["items"] = ds.items_json or []
    return out


def _serialize_run(run: EvaluationRun, dataset_name: str | None = None, include_cases: bool = False) -> dict[str, Any]:
    out = {
        "id": str(run.id),
        "dataset_id": str(run.dataset_id),
        "dataset_name": dataset_name,
        "status": run.status,
        "config": run.config_json or {},
        "metrics": run.metrics_json or {},
        "avg_latency_ms": run.avg_latency_ms,
        "error_message": run.error_message,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
    if include_cases:
        out["case_results"] = run.case_results_json or []
    return out


@router.get("/capabilities")
def evaluation_capabilities(
    workspace_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
) -> dict[str, Any]:
    return get_evaluation_capabilities()


@router.post("/seed-sample", status_code=status.HTTP_201_CREATED)
def seed_sample(
    workspace_id: uuid.UUID,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    res = seed_sample_corpus_and_dataset(db, workspace_id=workspace_id, owner_id=user.id)
    record_audit_event(
        db,
        event_type="evaluation.sample_seeded",
        workspace_id=workspace_id,
        user_id=user.id,
        resource_type="evaluation_dataset",
        resource_id=res["dataset"]["id"],
        metadata={
            "seeded_count": len(res["seeded_documents"]),
            "reused_count": len(res["reused_documents"]),
        },
    )
    db.commit()
    return res


@router.get("/datasets")
def list_datasets(
    workspace_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.scalars(
        select(EvaluationDataset)
        .where(EvaluationDataset.workspace_id == workspace_id)
        .order_by(desc(EvaluationDataset.created_at))
    ).all()
    return {"items": [_serialize_dataset(d, include_items=False) for d in rows]}


@router.get("/datasets/{dataset_id}")
def get_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ds = db.scalar(
        select(EvaluationDataset).where(
            EvaluationDataset.id == dataset_id,
            EvaluationDataset.workspace_id == workspace_id,
        )
    )
    if ds is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation dataset not found.")
    return _serialize_dataset(ds, include_items=True)


@router.post("/datasets", status_code=status.HTTP_201_CREATED)
def create_dataset(
    workspace_id: uuid.UUID,
    payload: DatasetCreateRequest,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ds = EvaluationDataset(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        items_json=[item.model_dump() for item in payload.items],
        created_by=user.id,
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)
    return _serialize_dataset(ds, include_items=True)


@router.delete("/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> None:
    ds = db.scalar(
        select(EvaluationDataset).where(
            EvaluationDataset.id == dataset_id,
            EvaluationDataset.workspace_id == workspace_id,
        )
    )
    if ds is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation dataset not found.")
    db.delete(ds)
    db.commit()


@router.get("/runs")
def list_runs(
    workspace_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(EvaluationRun, EvaluationDataset.name)
        .join(EvaluationDataset, EvaluationDataset.id == EvaluationRun.dataset_id)
        .where(EvaluationDataset.workspace_id == workspace_id)
        .order_by(desc(EvaluationRun.created_at))
        .limit(50)
    ).all()
    return {"items": [_serialize_run(run, ds_name, include_cases=False) for run, ds_name in rows]}


@router.get("/runs/{run_id}")
def get_run(
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.execute(
        select(EvaluationRun, EvaluationDataset.name)
        .join(EvaluationDataset, EvaluationDataset.id == EvaluationRun.dataset_id)
        .where(
            EvaluationRun.id == run_id,
            EvaluationDataset.workspace_id == workspace_id,
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation run not found.")
    run, ds_name = row
    return _serialize_run(run, ds_name, include_cases=True)


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def run_evaluation(
    workspace_id: uuid.UUID,
    payload: RunEvalRequest,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(require_workspace_role("editor")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ds = db.scalar(
        select(EvaluationDataset).where(
            EvaluationDataset.id == payload.dataset_id,
            EvaluationDataset.workspace_id == workspace_id,
        )
    )
    if ds is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation dataset not found.")
    items = list(ds.items_json or [])
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Evaluation dataset has no test items.")

    config_dict = {
        "label": (payload.label or "").strip() or (
            f"Rerank {'ON' if payload.rerank_enabled else 'OFF'} • Judge {'ON' if payload.use_llm_judge else 'OFF'}"
        ),
        "rerank_enabled": payload.rerank_enabled,
        "use_llm_judge": payload.use_llm_judge,
        "dense_top_k": payload.dense_top_k,
        "bm25_top_k": payload.bm25_top_k,
        "final_context_count": payload.final_context_count,
        "reasoning_mode": payload.reasoning_mode,
    }
    run = EvaluationRun(
        dataset_id=ds.id,
        status="RUNNING",
        config_json=config_dict,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    try:
        res = evaluate_dataset(
            db,
            workspace_id=workspace_id,
            user_id=user.id,
            role=membership.role,
            items=items,
            config=config_dict,
        )
        run.status = "COMPLETED"
        run.metrics_json = res["metrics"]
        run.case_results_json = res["case_results"]
        run.avg_latency_ms = res["avg_latency_ms"]
        run.finished_at = datetime.now(timezone.utc)
        record_audit_event(
            db,
            event_type="evaluation.run_completed",
            workspace_id=workspace_id,
            user_id=user.id,
            resource_type="evaluation_run",
            resource_id=str(run.id),
            metadata={
                "dataset_id": str(ds.id),
                "pass_rate": res["metrics"]["pass_rate"],
                "faithfulness": res["metrics"]["faithfulness"],
                "context_recall": res["metrics"]["context_recall"],
                "avg_latency_ms": res["avg_latency_ms"],
                "rerank_enabled": payload.rerank_enabled,
            },
        )
        db.commit()
        db.refresh(run)
    except Exception as exc:
        logger.exception("Evaluation run failed: %s", exc)
        run.status = "FAILED"
        run.error_message = str(exc)[:2000]
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Evaluation run failed: {exc}",
        )

    return _serialize_run(run, ds.name, include_cases=True)
