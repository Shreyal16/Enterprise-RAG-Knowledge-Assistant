from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_membership
from app.core.config import get_settings
from app.core.database import SessionLocal, get_db
from app.models.chat import ChatMessage, Conversation, Feedback
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.rag.citations.validator import validate_and_build_citations
from app.rag.generation.ollama_manager import get_model_manager
from app.rag.generation.prompt_builder import ABSTENTION_FALLBACK, build_grounded_prompt
from app.rag.reasoning.multi_doc import (
    build_multi_doc_plan,
    build_multi_doc_prompt,
    list_accessible_workspace_documents,
    run_multi_doc_retrieval,
)
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval
from app.repositories.audit_repo import record_audit_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Chat & Grounded Generation"])


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ChatStreamRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    rerank_enabled: bool = True
    use_llm_rewrite: bool = False
    final_context_count: int | None = Field(default=None, ge=1, le=12)
    min_rerank_score_threshold: float | None = Field(default=None, ge=-20.0, le=20.0)
    document_ids: list[uuid.UUID] | None = None
    reasoning_mode: Literal["auto", "single", "multi"] = "auto"
    num_ctx: int | None = Field(default=None, ge=512, le=8192)
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    max_tokens: int = Field(default=512, ge=32, le=2048)


class FeedbackRequest(BaseModel):
    rating: Literal[1, -1]
    comment: str | None = Field(default=None, max_length=1000)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _make_title(question: str) -> str:
    cleaned = " ".join(question.split()).strip()
    if len(cleaned) <= 64:
        return cleaned or "New Conversation"
    return cleaned[:64].rsplit(" ", 1)[0] + "…"


def _serialize_conversation(conv: Conversation, message_count: int | None = None) -> dict[str, Any]:
    out = {
        "id": str(conv.id),
        "workspace_id": str(conv.workspace_id),
        "title": conv.title,
        "created_at": conv.created_at.isoformat(),
        "updated_at": conv.updated_at.isoformat(),
    }
    if message_count is not None:
        out["message_count"] = message_count
    return out


def _serialize_message(msg: ChatMessage, user_feedback: Feedback | None = None) -> dict[str, Any]:
    return {
        "id": str(msg.id),
        "conversation_id": str(msg.conversation_id),
        "role": msg.role,
        "content": msg.content,
        "citations": msg.citations_json or [],
        "retrieved_chunk_ids": msg.retrieved_chunk_ids or [],
        "model_meta": msg.model_meta_json or {},
        "abstained": bool(msg.abstained),
        "feedback": (
            {"rating": user_feedback.rating, "comment": user_feedback.comment}
            if user_feedback is not None
            else None
        ),
        "created_at": msg.created_at.isoformat(),
    }


def _get_owned_conversation(
    db: Session,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Conversation:
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == workspace_id,
        )
    )
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    if conv.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Conversation access denied.")
    return conv


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(
    workspace_id: uuid.UUID,
    payload: ConversationCreateRequest | None = None,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    title = (payload.title.strip() if payload and payload.title else "") or "New Conversation"
    conv = Conversation(workspace_id=workspace_id, user_id=user.id, title=title)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _serialize_conversation(conv, message_count=0)


@router.get("/conversations")
def list_conversations(
    workspace_id: uuid.UUID,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    convs = db.scalars(
        select(Conversation)
        .where(Conversation.workspace_id == workspace_id, Conversation.user_id == user.id)
        .order_by(desc(Conversation.updated_at))
        .limit(100)
    ).all()
    items = []
    for c in convs:
        count = len(c.messages)
        items.append(_serialize_conversation(c, message_count=count))
    return {"items": items}


@router.get("/conversations/{conversation_id}")
def get_conversation_detail(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = _get_owned_conversation(db, workspace_id, conversation_id, user.id)
    messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conv.id)
        .order_by(ChatMessage.created_at.asc())
    ).all()
    msg_ids = [m.id for m in messages]
    fb_map: dict[uuid.UUID, Feedback] = {}
    if msg_ids:
        fbs = db.scalars(
            select(Feedback).where(Feedback.message_id.in_(msg_ids), Feedback.user_id == user.id)
        ).all()
        fb_map = {f.message_id: f for f in fbs}
    return {
        **_serialize_conversation(conv, message_count=len(messages)),
        "messages": [_serialize_message(m, fb_map.get(m.id)) for m in messages],
    }


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> None:
    conv = _get_owned_conversation(db, workspace_id, conversation_id, user.id)
    db.delete(conv)
    db.commit()


@router.post("/conversations/{conversation_id}/messages/stream")
def stream_chat_message(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: ChatStreamRequest,
    user: User = Depends(get_current_user),
    membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question cannot be blank.")

    # Enforce workspace membership and conversation ownership before opening the stream.
    conv = _get_owned_conversation(db, workspace_id, conversation_id, user.id)
    user_id = user.id
    user_role = membership.role
    conv_id = conv.id
    existing_title = conv.title

    def event_stream() -> Iterator[str]:
        cfg = get_settings()
        t_start = time.perf_counter()
        stream_db = SessionLocal()
        try:
            s_conv = stream_db.get(Conversation, conv_id)
            if s_conv is None:
                yield _sse("error", {"detail": "Conversation no longer exists."})
                return

            # Load recent history prior to inserting this question
            prior_msgs = stream_db.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == conv_id)
                .order_by(ChatMessage.created_at.desc())
                .limit(4)
            ).all()
            history = [
                {"role": m.role, "content": m.content}
                for m in reversed(prior_msgs)
            ]

            new_title = existing_title
            if not prior_msgs and (not s_conv.title or s_conv.title == "New Conversation"):
                new_title = _make_title(question)
                s_conv.title = new_title

            user_msg = ChatMessage(
                conversation_id=conv_id,
                role="user",
                content=question,
            )
            stream_db.add(user_msg)
            s_conv.updated_at = datetime.now(timezone.utc)
            stream_db.commit()
            stream_db.refresh(user_msg)

            all_accessible_docs, inaccessible_req_count = list_accessible_workspace_documents(
                stream_db,
                workspace_id=workspace_id,
                user_id=user_id,
                role=user_role,
                document_ids=payload.document_ids,
                indexed_only=False,
            )
            accessible_docs = [d for d in all_accessible_docs if d.status == "INDEXED"]
            plan = build_multi_doc_plan(
                question,
                accessible_docs,
                mode=payload.reasoning_mode,
                explicit_doc_ids=payload.document_ids,
                all_accessible_docs=all_accessible_docs,
                inaccessible_requested_count=inaccessible_req_count,
            )

            use_multi_doc = plan.is_multi_doc and len(accessible_docs) >= 2
            md_res = None
            multi_doc_meta: dict[str, Any] | None = None
            effective_num_ctx = payload.num_ctx
            effective_max_tokens = payload.max_tokens

            if use_multi_doc:
                yield _sse(
                    "status",
                    {
                        "stage": "decomposing",
                        "message": f"Multi-document {plan.intent.replace('_', ' ')}: searching {len(plan.target_document_names)} doc(s)…",
                        "title": new_title,
                        "user_message_id": str(user_msg.id),
                    },
                )
                md_res = run_multi_doc_retrieval(
                    stream_db,
                    query=question,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=user_role,
                    plan=plan,
                    accessible_docs=accessible_docs,
                    rerank_enabled=payload.rerank_enabled,
                    max_total_chunks=max(payload.final_context_count or 8, 6),
                    max_per_doc=3,
                    settings=cfg,
                )
                selected = md_res.selected_context
                multi_doc_meta = md_res.to_meta_dict()
                effective_num_ctx = payload.num_ctx or md_res.recommended_num_ctx
                effective_max_tokens = max(payload.max_tokens, 768)
                ret_bm25_meta = md_res.bm25_meta
                ret_rr_device = md_res.reranker_device
                ret_rr_reason = md_res.reranker_reason
                ret_timings = md_res.timings_ms
                yield _sse("reasoning", multi_doc_meta)
                yield _sse(
                    "retrieval",
                    {
                        "selected_context": [c.to_dict() for c in selected],
                        "counts": {"selected": len(selected), "documents_covered": len(md_res.covered_document_names)},
                        "bm25_meta": ret_bm25_meta,
                        "reranker_device": ret_rr_device,
                        "reranker_reason": ret_rr_reason,
                        "timings_ms": ret_timings,
                    },
                )
            else:
                yield _sse(
                    "status",
                    {
                        "stage": "retrieving",
                        "message": "Searching knowledge base and reranking evidence…",
                        "title": new_title,
                        "user_message_id": str(user_msg.id),
                    },
                )

                rc = RetrievalConfig(
                    rerank_enabled=payload.rerank_enabled,
                    use_llm_rewrite=payload.use_llm_rewrite,
                    final_context_count=payload.final_context_count,
                    min_rerank_score_threshold=payload.min_rerank_score_threshold,
                    document_ids=payload.document_ids,
                )
                ret = run_hybrid_retrieval(
                    stream_db,
                    query=question,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=user_role,
                    config=rc,
                    settings=cfg,
                )
                selected = ret.selected_context
                ret_bm25_meta = ret.bm25_meta
                ret_rr_device = ret.reranker_device
                ret_rr_reason = ret.reranker_reason
                ret_timings = ret.timings_ms
                yield _sse(
                    "retrieval",
                    {
                        "selected_context": [c.to_dict() for c in selected],
                        "counts": {
                            "dense": len(ret.dense_results),
                            "bm25": len(ret.bm25_results),
                            "rrf": len(ret.rrf_results),
                            "reranked": len(ret.reranked_results),
                            "selected": len(selected),
                        },
                        "bm25_meta": ret_bm25_meta,
                        "reranker_device": ret_rr_device,
                        "reranker_reason": ret_rr_reason,
                        "timings_ms": ret_timings,
                    },
                )

            # Fast abstention path when no evidence passes retrieval/reranking cutoffs
            if not selected:
                total_ms = round((time.perf_counter() - t_start) * 1000, 1)
                model_meta = {
                    "model": cfg.llm_model,
                    "skipped_llm": True,
                    "reason": "no_relevant_evidence",
                    "num_ctx": effective_num_ctx or cfg.llm_context_size,
                    "eval_tokens": 0,
                    "eval_tok_per_s": None,
                    "load_time_s": 0.0,
                    "latency_ms": 0.0,
                    "total_ms": total_ms,
                    "allocation": None,
                    "retrieval_timings_ms": ret_timings,
                    "reranker_device": ret_rr_device,
                    "reranker_reason": ret_rr_reason,
                    "bm25_meta": ret_bm25_meta,
                    "invalid_citation_ids": [],
                    "multi_doc": multi_doc_meta,
                }
                asst_msg = ChatMessage(
                    conversation_id=conv_id,
                    role="assistant",
                    content=ABSTENTION_FALLBACK,
                    citations_json=[],
                    retrieved_chunk_ids=[],
                    model_meta_json=model_meta,
                    abstained=True,
                )
                stream_db.add(asst_msg)
                s_conv.updated_at = datetime.now(timezone.utc)
                record_audit_event(
                    stream_db,
                    event_type="chat.query_abstained",
                    user_id=user_id,
                    workspace_id=workspace_id,
                    resource_type="conversation",
                    resource_id=str(conv_id),
                    metadata={"total_ms": total_ms, "evidence_count": 0},
                )
                stream_db.commit()
                stream_db.refresh(asst_msg)

                yield _sse("token", {"text": ABSTENTION_FALLBACK})
                yield _sse(
                    "citations",
                    {
                        "cleaned_answer": ABSTENTION_FALLBACK,
                        "citations": [],
                        "invalid_citation_ids": [],
                        "abstained": True,
                    },
                )
                yield _sse("meta", model_meta)
                yield _sse(
                    "done",
                    {
                        "message_id": str(asst_msg.id),
                        "conversation_id": str(conv_id),
                        "title": new_title,
                        "abstained": True,
                    },
                )
                return

            yield _sse(
                "status",
                {
                    "stage": "generating",
                    "message": f"Generating grounded answer with local {cfg.llm_model}…",
                    "title": new_title,
                },
            )

            if use_multi_doc and md_res is not None:
                system_prompt, user_prompt = build_multi_doc_prompt(
                    question=question,
                    evidence=selected,
                    multi_doc_result=md_res,
                    history=history,
                )
            else:
                system_prompt, user_prompt = build_grounded_prompt(
                    question=question,
                    evidence=selected,
                    history=history,
                )

            llm_mgr = get_model_manager(cfg)
            raw_parts: list[str] = []
            llm_meta: dict[str, Any] = {}
            for evt in llm_mgr.stream_generate(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                num_ctx=effective_num_ctx,
                temperature=payload.temperature,
                max_tokens=effective_max_tokens,
            ):
                if evt["type"] == "token":
                    raw_parts.append(evt["text"])
                    yield _sse("token", {"text": evt["text"]})
                elif evt["type"] == "meta":
                    llm_meta = evt

            raw_answer = "".join(raw_parts).strip()
            val = validate_and_build_citations(raw_answer, selected, query=question)
            total_ms = round((time.perf_counter() - t_start) * 1000, 1)

            # Finalize 5-stage coverage AFTER backend citation validation so `coverage_complete`
            # requires every requested/target indexed document to be BOTH retrieved AND supported.
            if use_multi_doc and md_res is not None:
                supported_docs = [] if val.abstained else sorted({c["document_name"] for c in val.citations})
                multi_doc_meta = md_res.to_meta_dict(supported_doc_names=supported_docs)
                yield _sse("reasoning", multi_doc_meta)

            model_meta = {
                "model": llm_meta.get("model", cfg.llm_model),
                "skipped_llm": False,
                "num_ctx": llm_meta.get("num_ctx", effective_num_ctx or cfg.llm_context_size),
                "think": llm_meta.get("think", False),
                "eval_tokens": llm_meta.get("eval_tokens", 0),
                "eval_tok_per_s": llm_meta.get("eval_tok_per_s"),
                "load_time_s": llm_meta.get("load_time_s", 0.0),
                "latency_ms": llm_meta.get("latency_ms", 0.0),
                "total_ms": total_ms,
                "allocation": llm_meta.get("allocation"),
                "retrieval_timings_ms": ret_timings,
                "reranker_device": ret_rr_device,
                "reranker_reason": ret_rr_reason,
                "bm25_meta": ret_bm25_meta,
                "invalid_citation_ids": val.invalid_citation_ids,
                "multi_doc": multi_doc_meta,
            }

            asst_msg = ChatMessage(
                conversation_id=conv_id,
                role="assistant",
                content=val.cleaned_answer,
                citations_json=val.citations,
                retrieved_chunk_ids=[c.chunk_id for c in selected],
                model_meta_json=model_meta,
                abstained=val.abstained,
            )
            stream_db.add(asst_msg)
            s_conv.updated_at = datetime.now(timezone.utc)
            record_audit_event(
                stream_db,
                event_type="chat.query_answered" if not val.abstained else "chat.query_abstained",
                user_id=user_id,
                workspace_id=workspace_id,
                resource_type="conversation",
                resource_id=str(conv_id),
                metadata={
                    "total_ms": total_ms,
                    "llm_ms": model_meta["latency_ms"],
                    "citation_count": len(val.citations),
                    "invalid_citation_ids": val.invalid_citation_ids,
                    "evidence_count": len(selected),
                },
            )
            stream_db.commit()
            stream_db.refresh(asst_msg)

            yield _sse(
                "citations",
                {
                    "cleaned_answer": val.cleaned_answer,
                    "citations": val.citations,
                    "invalid_citation_ids": val.invalid_citation_ids,
                    "abstained": val.abstained,
                },
            )
            yield _sse("meta", model_meta)
            yield _sse(
                "done",
                {
                    "message_id": str(asst_msg.id),
                    "conversation_id": str(conv_id),
                    "title": new_title,
                    "abstained": val.abstained,
                },
            )
        except Exception as exc:
            logger.exception("Chat streaming error: %s", exc)
            try:
                stream_db.rollback()
            except Exception:
                pass
            yield _sse("error", {"detail": str(exc)})
        finally:
            stream_db.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/messages/{message_id}/feedback")
def submit_feedback(
    workspace_id: uuid.UUID,
    message_id: uuid.UUID,
    payload: FeedbackRequest,
    user: User = Depends(get_current_user),
    _membership: WorkspaceMembership = Depends(get_workspace_membership),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    msg = db.get(ChatMessage, message_id)
    if msg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found.")
    conv = db.get(Conversation, msg.conversation_id)
    if conv is None or conv.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found in workspace.")
    if conv.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot submit feedback for another user's conversation.")
    if msg.role != "assistant":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Feedback applies only to assistant messages.")

    existing = db.scalar(
        select(Feedback).where(Feedback.message_id == msg.id, Feedback.user_id == user.id)
    )
    if existing is not None:
        existing.rating = payload.rating
        existing.comment = payload.comment
        fb = existing
    else:
        fb = Feedback(
            message_id=msg.id,
            user_id=user.id,
            rating=payload.rating,
            comment=payload.comment,
        )
        db.add(fb)
    db.commit()
    db.refresh(fb)
    return {
        "id": str(fb.id),
        "message_id": str(fb.message_id),
        "rating": fb.rating,
        "comment": fb.comment,
        "created_at": fb.created_at.isoformat(),
    }
