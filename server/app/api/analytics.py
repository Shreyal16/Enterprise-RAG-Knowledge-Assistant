from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_membership
from app.core.config import get_settings
from app.core.database import get_db
from app.core.gpu_manager import get_gpu_manager
from app.models.chat import ChatMessage, Conversation, Feedback
from app.models.document import Document, DocumentChunk, DocumentVersion
from app.models.evaluation import AuditEvent, EvaluationDataset, EvaluationRun
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.repositories.index_state_repo import get_workspace_index_generation

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["Analytics & Audit"])

PROCESSING_STATES = {"QUEUED", "PARSING", "CHUNKING", "EMBEDDING", "INDEXING"}


def _authorized_doc_clause(workspace_id: uuid.UUID, user_id: uuid.UUID, role: str):
    if role == "admin":
        return (Document.workspace_id == workspace_id,)
    return (
        Document.workspace_id == workspace_id,
        or_(Document.visibility == "workspace", Document.owner_id == user_id),
    )


@router.get("/summary")
def get_analytics_summary(
    workspace_id: uuid.UUID,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = get_settings()
    doc_clauses = _authorized_doc_clause(workspace_id, user.id, membership.role)

    # 1. Authorized document status counts
    docs = list(db.scalars(select(Document).where(*doc_clauses)).all())
    auth_doc_ids = [d.id for d in docs]
    status_counts: dict[str, int] = defaultdict(int)
    for d in docs:
        status_counts[d.status] += 1

    total_docs = len(docs)
    indexed_docs = status_counts.get("INDEXED", 0)
    failed_docs = status_counts.get("FAILED", 0)
    uploaded_docs = status_counts.get("UPLOADED", 0)
    processing_docs = sum(status_counts.get(s, 0) for s in PROCESSING_STATES)

    # 2. Chunk count & avg ingestion time over authorized docs
    total_chunks = 0
    avg_ingestion_ms: float | None = None
    if auth_doc_ids:
        total_chunks = int(
            db.scalar(
                select(func.count(DocumentChunk.chunk_id)).where(
                    DocumentChunk.document_id.in_(auth_doc_ids)
                )
            )
            or 0
        )
        avg_ing = db.scalar(
            select(func.avg(DocumentVersion.ingestion_ms)).where(
                DocumentVersion.document_id.in_(auth_doc_ids),
                DocumentVersion.ingestion_ms.is_not(None),
            )
        )
        if avg_ing is not None:
            avg_ingestion_ms = round(float(avg_ing), 1)

    # 3. Conversations, queries, abstentions, latency, tok/s (workspace-scoped)
    conv_ids = list(
        db.scalars(
            select(Conversation.id).where(Conversation.workspace_id == workspace_id)
        ).all()
    )
    total_conversations = len(conv_ids)
    total_queries = 0
    abstained_queries = 0
    total_ms_samples: list[float] = []
    llm_ms_samples: list[float] = []
    tok_s_samples: list[float] = []
    fb_pos = 0
    fb_neg = 0

    if conv_ids:
        asst_msgs = list(
            db.scalars(
                select(ChatMessage).where(
                    ChatMessage.conversation_id.in_(conv_ids),
                    ChatMessage.role == "assistant",
                )
            ).all()
        )
        total_queries = len(asst_msgs)
        for m in asst_msgs:
            if m.abstained:
                abstained_queries += 1
            meta = m.model_meta_json or {}
            if isinstance(meta.get("total_ms"), (int, float)):
                total_ms_samples.append(float(meta["total_ms"]))
            if isinstance(meta.get("latency_ms"), (int, float)) and meta["latency_ms"] > 0:
                llm_ms_samples.append(float(meta["latency_ms"]))
            if isinstance(meta.get("eval_tok_per_s"), (int, float)) and meta["eval_tok_per_s"] > 0:
                tok_s_samples.append(float(meta["eval_tok_per_s"]))

        msg_ids = [m.id for m in asst_msgs]
        if msg_ids:
            fb_rows = db.execute(
                select(Feedback.rating, func.count(Feedback.id))
                .where(Feedback.message_id.in_(msg_ids))
                .group_by(Feedback.rating)
            ).all()
            for rating, cnt in fb_rows:
                if rating == 1:
                    fb_pos += int(cnt)
                elif rating == -1:
                    fb_neg += int(cnt)

    avg_query_latency_ms = round(sum(total_ms_samples) / len(total_ms_samples), 1) if total_ms_samples else None
    avg_llm_latency_ms = round(sum(llm_ms_samples) / len(llm_ms_samples), 1) if llm_ms_samples else None
    avg_tok_per_s = round(sum(tok_s_samples) / len(tok_s_samples), 2) if tok_s_samples else None
    fb_total = fb_pos + fb_neg
    satisfaction_rate = round(fb_pos / fb_total, 4) if fb_total > 0 else None
    abstention_rate = round(abstained_queries / total_queries, 4) if total_queries > 0 else None

    # 4. Latest completed evaluation run in workspace
    latest_eval_row = db.execute(
        select(EvaluationRun, EvaluationDataset.name)
        .join(EvaluationDataset, EvaluationDataset.id == EvaluationRun.dataset_id)
        .where(
            EvaluationDataset.workspace_id == workspace_id,
            EvaluationRun.status == "COMPLETED",
        )
        .order_by(desc(EvaluationRun.finished_at))
        .limit(1)
    ).first()
    latest_evaluation = None
    if latest_eval_row is not None:
        run, ds_name = latest_eval_row
        latest_evaluation = {
            "run_id": str(run.id),
            "dataset_name": ds_name,
            "label": (run.config_json or {}).get("label"),
            "use_llm_judge": bool((run.config_json or {}).get("use_llm_judge", True)),
            "metrics": run.metrics_json or {},
            "avg_latency_ms": run.avg_latency_ms,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        }

    # 5. Failed documents / jobs (authorized only)
    failed_list = [
        {
            "document_id": str(d.id),
            "filename": d.filename,
            "error_message": (d.error_message or "Processing failed")[:300],
            "updated_at": d.updated_at.isoformat(),
        }
        for d in sorted(
            (d for d in docs if d.status == "FAILED"),
            key=lambda x: x.updated_at,
            reverse=True,
        )[:15]
    ]

    # 6. Authoritative PG BM25 generation + Live GPU/Model status
    index_gen = get_workspace_index_generation(db, workspace_id)
    gpu_mgr = get_gpu_manager()
    gpu_snap = gpu_mgr.query_gpu().to_dict()
    loaded_models = gpu_mgr.query_ollama_allocation()

    return {
        "workspace_id": str(workspace_id),
        "role": membership.role,
        "documents": {
            "total": total_docs,
            "indexed": indexed_docs,
            "failed": failed_docs,
            "processing": processing_docs,
            "uploaded": uploaded_docs,
            "total_chunks": total_chunks,
            "avg_ingestion_ms": avg_ingestion_ms,
            "index_generation": index_gen,
            "by_status": dict(status_counts),
        },
        "chat": {
            "total_conversations": total_conversations,
            "total_queries": total_queries,
            "abstained_queries": abstained_queries,
            "abstention_rate": abstention_rate,
            "avg_query_latency_ms": avg_query_latency_ms,
            "avg_llm_latency_ms": avg_llm_latency_ms,
            "avg_tok_per_s": avg_tok_per_s,
            "feedback_positive": fb_pos,
            "feedback_negative": fb_neg,
            "satisfaction_rate": satisfaction_rate,
        },
        "latest_evaluation": latest_evaluation,
        "failed_jobs": failed_list,
        "models": {
            "llm_model": cfg.llm_model,
            "llm_context_size": cfg.llm_context_size,
            "embedding_model": cfg.embedding_model,
            "embedding_dimensions": cfg.embedding_dimensions,
            "reranker_model": cfg.reranker_model,
            "ocr_engine": cfg.ocr_engine,
            "loaded_ollama_models": loaded_models,
        },
        "gpu": gpu_snap,
    }


@router.get("/query-stats")
def get_query_stats(
    workspace_id: uuid.UUID,
    days: int = Query(default=14, ge=1, le=90),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    conv_ids = list(
        db.scalars(
            select(Conversation.id).where(Conversation.workspace_id == workspace_id)
        ).all()
    )
    buckets: dict[str, dict[str, Any]] = {}
    if conv_ids:
        msgs = list(
            db.scalars(
                select(ChatMessage).where(
                    ChatMessage.conversation_id.in_(conv_ids),
                    ChatMessage.role == "assistant",
                    ChatMessage.created_at >= since,
                )
            ).all()
        )
        for m in msgs:
            day_key = m.created_at.strftime("%Y-%m-%d")
            b = buckets.setdefault(
                day_key,
                {"date": day_key, "queries": 0, "abstained": 0, "_lat": []},
            )
            b["queries"] += 1
            if m.abstained:
                b["abstained"] += 1
            meta = m.model_meta_json or {}
            if isinstance(meta.get("total_ms"), (int, float)):
                b["_lat"].append(float(meta["total_ms"]))

    series = []
    for k in sorted(buckets.keys()):
        b = buckets[k]
        lats = b.pop("_lat")
        b["avg_latency_ms"] = round(sum(lats) / len(lats), 1) if lats else None
        series.append(b)
    return {"days": days, "series": series}


@router.get("/activity")
def get_workspace_activity(
    workspace_id: uuid.UUID,
    event_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clauses = [AuditEvent.workspace_id == workspace_id]
    if event_type:
        clauses.append(AuditEvent.event_type == event_type)
    # Non-admins see workspace-level aggregate events plus strictly their own events
    # (prevents revealing metadata/IDs of another user's restricted documents).
    if membership.role != "admin":
        clauses.append(
            or_(
                AuditEvent.user_id == user.id,
                AuditEvent.event_type.in_(
                    [
                        "evaluation.run_completed",
                        "evaluation.sample_seeded",
                        "workspace.created",
                    ]
                ),
            )
        )

    total = int(db.scalar(select(func.count(AuditEvent.id)).where(*clauses)) or 0)
    rows = list(
        db.scalars(
            select(AuditEvent)
            .where(*clauses)
            .order_by(desc(AuditEvent.created_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    user_ids = {r.user_id for r in rows if r.user_id is not None}
    user_map: dict[uuid.UUID, str] = {}
    if user_ids:
        for u in db.scalars(select(User).where(User.id.in_(user_ids))).all():
            user_map[u.id] = u.email

    # Distinct event types for filter dropdown
    ev_types = sorted(
        {
            t
            for t in db.scalars(
                select(AuditEvent.event_type)
                .where(AuditEvent.workspace_id == workspace_id)
                .distinct()
            ).all()
            if t
        }
    )

    return {
        "items": [
            {
                "id": str(r.id),
                "event_type": r.event_type,
                "user_email": user_map.get(r.user_id) if r.user_id else None,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "metadata": r.metadata_json or {},
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "event_types": ev_types,
    }
