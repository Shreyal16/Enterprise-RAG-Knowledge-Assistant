from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from rank_bm25 import BM25Plus
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.redis_client import get_cached_workspace_generation, set_cached_workspace_generation
from app.ingestion.chunker import tokenize_for_bm25
from app.models.document import Document, DocumentChunk
from app.rag.retrieval.types import RetrievedCandidate
from app.repositories.index_state_repo import get_workspace_index_generation

logger = logging.getLogger(__name__)


@dataclass
class _CachedChunkMeta:
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int | None
    page_end: int | None
    section_heading: str | None
    chunk_type: str
    extracted_text: str
    content_hash: str
    visibility: str
    owner_id: str | None
    ocr_meta: dict[str, Any] | None = None


@dataclass
class _WorkspaceBM25Entry:
    generation: int
    bm25: BM25Plus | None
    token_sets: list[set[str]]
    items: list[_CachedChunkMeta]
    last_pg_reconcile_ts: float


class PostgresBM25Retriever:
    """In-memory rank-bm25 backed durably by PostgreSQL chunks & workspace_index_state.

    Consistency model:
    - Redis/Memurai caches the generation counter for fast invalidation hints.
    - Whenever Redis key is missing, Redis is unavailable, OR reconcile interval elapsed,
      PostgreSQL workspace_index_state.index_generation is queried authoritatively.
    - Rebuilds atomically under lock whenever authoritative_gen != cached_gen.
    - Enforces workspace & visibility permissions before returning results.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._lock = threading.RLock()
        self._cache: dict[str, _WorkspaceBM25Entry] = {}

    def invalidate_local(self, workspace_id: str | uuid.UUID) -> None:
        with self._lock:
            self._cache.pop(str(workspace_id), None)

    def _get_or_rebuild(self, db: Session, workspace_id: uuid.UUID) -> tuple[_WorkspaceBM25Entry, dict[str, Any]]:
        ws_key = str(workspace_id)
        now = time.monotonic()
        reconcile_interval = self.settings.bm25_reconcile_interval_seconds

        cached = self._cache.get(ws_key)
        redis_gen = get_cached_workspace_generation(ws_key)
        reconciled_from_pg = False

        needs_pg_check = (
            redis_gen is None
            or cached is None
            or (now - cached.last_pg_reconcile_ts) >= reconcile_interval
        )

        if needs_pg_check:
            auth_gen = get_workspace_index_generation(db, workspace_id)
            reconciled_from_pg = True
            if redis_gen is None or redis_gen != auth_gen:
                set_cached_workspace_generation(ws_key, auth_gen)
        else:
            auth_gen = redis_gen

        if cached is not None and cached.generation == auth_gen:
            if reconciled_from_pg:
                cached.last_pg_reconcile_ts = now
            return cached, {
                "cache_hit": True,
                "rebuilt": False,
                "reconciled_from_pg": reconciled_from_pg,
                "index_generation": auth_gen,
                "corpus_size": len(cached.items),
            }

        # Rebuild from canonical PostgreSQL document_chunks
        with self._lock:
            rows = db.execute(
                select(DocumentChunk, Document.visibility, Document.owner_id)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(DocumentChunk.workspace_id == workspace_id)
                .order_by(DocumentChunk.created_at.asc())
            ).all()

            items: list[_CachedChunkMeta] = []
            corpus: list[list[str]] = []
            for ch, vis, own in rows:
                toks = list(ch.bm25_tokens or [])
                if not toks:
                    toks = tokenize_for_bm25(ch.extracted_text)
                if not toks:
                    toks = ["__empty__"]
                items.append(
                    _CachedChunkMeta(
                        chunk_id=str(ch.chunk_id),
                        document_id=str(ch.document_id),
                        document_name=ch.document_name,
                        page_number=ch.page_number,
                        page_end=ch.page_end,
                        section_heading=ch.section_heading,
                        chunk_type=ch.chunk_type,
                        extracted_text=ch.extracted_text,
                        content_hash=ch.content_hash,
                        visibility=vis,
                        owner_id=str(own) if own else None,
                        ocr_meta=ch.ocr_meta_json,
                    )
                )
                corpus.append(toks)

            bm25 = BM25Plus(corpus) if corpus else None
            token_sets = [set(t) for t in corpus]
            entry = _WorkspaceBM25Entry(
                generation=auth_gen,
                bm25=bm25,
                token_sets=token_sets,
                items=items,
                last_pg_reconcile_ts=now,
            )
            self._cache[ws_key] = entry
            logger.info(
                "Rebuilt BM25 index workspace=%s generation=%d chunks=%d",
                ws_key,
                auth_gen,
                len(items),
            )
            return entry, {
                "cache_hit": False,
                "rebuilt": True,
                "reconciled_from_pg": reconciled_from_pg,
                "index_generation": auth_gen,
                "corpus_size": len(items),
            }

    def search(
        self,
        db: Session,
        *,
        query: str,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        top_k: int | None = None,
        document_ids: list[uuid.UUID] | None = None,
    ) -> tuple[list[RetrievedCandidate], dict[str, Any]]:
        k = top_k or self.settings.bm25_top_k
        entry, meta = self._get_or_rebuild(db, workspace_id)
        if entry.bm25 is None or not entry.items:
            return [], meta

        q_tokens = tokenize_for_bm25(query)
        if not q_tokens:
            return [], meta
        q_set = set(q_tokens)

        allowed_docs = {str(d) for d in document_ids} if document_ids else None
        user_str = str(user_id)
        scores = entry.bm25.get_scores(q_tokens)

        ranked_indices = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)
        candidates: list[RetrievedCandidate] = []
        rank = 0
        for idx in ranked_indices:
            # BM25Plus guarantees positive IDF even in small corpora (df >= N/2);
            # require at least one actual lexical token hit to exclude non-matching chunks.
            if not (entry.token_sets[idx] & q_set):
                continue
            sc = float(scores[idx])
            if sc <= 0.0:
                continue
            item = entry.items[idx]
            if allowed_docs and item.document_id not in allowed_docs:
                continue
            if item.visibility == "restricted" and role != "admin" and item.owner_id != user_str:
                continue
            rank += 1
            candidates.append(
                RetrievedCandidate(
                    chunk_id=item.chunk_id,
                    document_id=item.document_id,
                    document_name=item.document_name,
                    page_number=item.page_number,
                    page_end=item.page_end,
                    section_heading=item.section_heading,
                    chunk_type=item.chunk_type,
                    extracted_text=item.extracted_text,
                    content_hash=item.content_hash,
                    visibility=item.visibility,
                    owner_id=item.owner_id,
                    bm25_score=sc,
                    bm25_rank=rank,
                    sources=["bm25"],
                    ocr_meta=item.ocr_meta,
                )
            )
            if len(candidates) >= k:
                break
        return candidates, meta


_bm25_retriever: PostgresBM25Retriever | None = None


def get_bm25_retriever() -> PostgresBM25Retriever:
    global _bm25_retriever
    if _bm25_retriever is None:
        _bm25_retriever = PostgresBM25Retriever()
    return _bm25_retriever
