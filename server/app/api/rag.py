from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_membership
from app.core.database import get_db
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval

router = APIRouter(prefix="/workspaces/{workspace_id}/rag", tags=["RAG Retrieval"])


class RetrievalRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    dense_top_k: int | None = Field(default=None, ge=1, le=100)
    bm25_top_k: int | None = Field(default=None, ge=1, le=100)
    rrf_k: int | None = Field(default=None, ge=1, le=200)
    rerank_candidate_count: int | None = Field(default=None, ge=1, le=100)
    rerank_enabled: bool = True
    final_context_count: int | None = Field(default=None, ge=1, le=20)
    min_similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    min_rerank_score_threshold: float | None = Field(default=None, ge=-20.0, le=20.0)
    context_token_budget: int = Field(default=1200, ge=100, le=6000)
    use_llm_rewrite: bool = False
    document_ids: list[uuid.UUID] | None = None


def _execute(workspace_id: uuid.UUID, payload: RetrievalRequest, user: User, membership: WorkspaceMembership, db: Session):
    if not payload.query.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Query cannot be blank.")
    rc = RetrievalConfig(
        dense_top_k=payload.dense_top_k,
        bm25_top_k=payload.bm25_top_k,
        rrf_k=payload.rrf_k,
        rerank_candidate_count=payload.rerank_candidate_count,
        rerank_enabled=payload.rerank_enabled,
        final_context_count=payload.final_context_count,
        min_similarity_threshold=payload.min_similarity_threshold,
        min_rerank_score_threshold=payload.min_rerank_score_threshold,
        context_token_budget=payload.context_token_budget,
        use_llm_rewrite=payload.use_llm_rewrite,
        document_ids=payload.document_ids,
    )
    return run_hybrid_retrieval(
        db,
        query=payload.query,
        workspace_id=workspace_id,
        user_id=user.id,
        role=membership.role,
        config=rc,
    )


@router.post("/retrieve")
def retrieve(
    workspace_id: uuid.UUID,
    payload: RetrievalRequest,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict:
    res = _execute(workspace_id, payload, user, membership, db)
    return {
        "query": res.analysis.original_query,
        "search_query": res.analysis.search_query,
        "selected_context": [c.to_dict() for c in res.selected_context],
        "bm25_meta": res.bm25_meta,
        "reranker_device": res.reranker_device,
        "reranker_reason": res.reranker_reason,
        "timings_ms": res.timings_ms,
    }


@router.post("/diagnostics")
def retrieval_diagnostics(
    workspace_id: uuid.UUID,
    payload: RetrievalRequest,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict:
    return _execute(workspace_id, payload, user, membership, db).to_diagnostics_dict()
