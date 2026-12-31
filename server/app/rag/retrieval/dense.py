from __future__ import annotations

import logging
import uuid

from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.document import Document, DocumentChunk
from app.rag.embeddings.provider import get_embedding_provider
from app.rag.retrieval.qdrant_store import QdrantStore
from app.rag.retrieval.types import RetrievedCandidate

logger = logging.getLogger(__name__)


class QdrantDenseRetriever:
    """Permission-aware dense semantic retrieval backed by shared native Qdrant + canonical PG text."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.store = QdrantStore(self.settings)

    def _build_filter(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        document_ids: list[uuid.UUID] | None = None,
    ) -> Filter:
        must = [FieldCondition(key="workspace_id", match=MatchValue(value=str(workspace_id)))]
        if document_ids:
            must.append(
                FieldCondition(
                    key="document_id",
                    match=MatchAny(any=[str(d) for d in document_ids]),
                )
            )
        if role == "admin":
            return Filter(must=must)
        # Non-admins see workspace-visible chunks OR their own restricted documents only
        should = [
            FieldCondition(key="visibility", match=MatchValue(value="workspace")),
            FieldCondition(key="owner_id", match=MatchValue(value=str(user_id))),
        ]
        return Filter(must=must, should=should)

    def search(
        self,
        db: Session,
        *,
        query: str,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        top_k: int | None = None,
        min_similarity: float | None = None,
        document_ids: list[uuid.UUID] | None = None,
    ) -> list[RetrievedCandidate]:
        if not self.store.client.collection_exists(self.store.collection):
            return []

        k = top_k or self.settings.dense_top_k
        min_sim = (
            self.settings.min_similarity_threshold if min_similarity is None else min_similarity
        )

        query_vec = get_embedding_provider(self.settings).embed_query(query)
        q_filter = self._build_filter(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            document_ids=document_ids,
        )
        points = self.store.client.query_points(
            collection_name=self.store.collection,
            query=query_vec,
            query_filter=q_filter,
            limit=k,
            with_payload=True,
        ).points

        if not points:
            return []

        scored_ids: list[tuple[uuid.UUID, float]] = []
        for pt in points:
            score = float(pt.score)
            if score < min_sim:
                continue
            scored_ids.append((uuid.UUID(str(pt.id)), score))

        if not scored_ids:
            return []

        # Hydrate canonical chunk text & double-check DB-level visibility/workspace isolation
        chunk_rows = db.execute(
            select(DocumentChunk, Document.visibility, Document.owner_id)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.workspace_id == workspace_id,
                DocumentChunk.chunk_id.in_([cid for cid, _ in scored_ids]),
            )
        ).all()
        by_id = {c.chunk_id: (c, vis, own) for c, vis, own in chunk_rows}

        candidates: list[RetrievedCandidate] = []
        rank = 0
        for cid, score in scored_ids:
            row = by_id.get(cid)
            if row is None:
                continue
            chunk, vis, own = row
            if vis == "restricted" and role != "admin" and own != user_id:
                continue
            rank += 1
            candidates.append(
                RetrievedCandidate(
                    chunk_id=str(chunk.chunk_id),
                    document_id=str(chunk.document_id),
                    document_name=chunk.document_name,
                    page_number=chunk.page_number,
                    page_end=chunk.page_end,
                    section_heading=chunk.section_heading,
                    chunk_type=chunk.chunk_type,
                    extracted_text=chunk.extracted_text,
                    content_hash=chunk.content_hash,
                    visibility=vis,
                    owner_id=str(own) if own else None,
                    dense_score=score,
                    dense_rank=rank,
                    sources=["dense"],
                    ocr_meta=chunk.ocr_meta_json,
                )
            )
        return candidates
