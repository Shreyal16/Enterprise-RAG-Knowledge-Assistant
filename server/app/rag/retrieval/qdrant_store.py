from __future__ import annotations

import logging
import uuid
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class QdrantStore:
    """Thin client wrapper for the single shared native Qdrant HTTP server."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.collection = self.settings.qdrant_collection
        self.client = QdrantClient(
            host=self.settings.qdrant_host,
            port=self.settings.qdrant_port,
            api_key=self.settings.qdrant_api_key or None,
            timeout=30.0,
        )

    def ensure_collection(self, vector_dim: int | None = None) -> None:
        dim = vector_dim or self.settings.embedding_dimensions
        if self.client.collection_exists(self.collection):
            info = self.client.get_collection(self.collection)
            existing_dim = info.config.params.vectors.size  # type: ignore[union-attr]
            if existing_dim != dim:
                raise ValueError(
                    f"Qdrant collection '{self.collection}' dimension mismatch: "
                    f"existing={existing_dim}, requested={dim}. Controlled re-indexing required."
                )
            return

        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        for field_name in ("workspace_id", "document_id", "visibility"):
            self.client.create_payload_index(
                collection_name=self.collection,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
            )
        logger.info("Created Qdrant collection=%s dim=%d", self.collection, dim)

    def upsert_chunks(self, points: list[dict[str, Any]], vector_dim: int | None = None) -> int:
        if not points:
            return 0
        self.ensure_collection(vector_dim)
        structs = [
            PointStruct(
                id=str(p["chunk_id"]),
                vector=p["vector"],
                payload={
                    "workspace_id": str(p["workspace_id"]),
                    "document_id": str(p["document_id"]),
                    "chunk_id": str(p["chunk_id"]),
                    "document_name": p["document_name"],
                    "page_number": p.get("page_number"),
                    "section_heading": p.get("section_heading"),
                    "document_version": p.get("document_version", 1),
                    "visibility": p.get("visibility", "workspace"),
                    "owner_id": str(p["owner_id"]) if p.get("owner_id") else None,
                    "chunk_type": p.get("chunk_type", "text"),
                    "has_ocr_regions": bool(p.get("has_ocr_regions", False)),
                    "ocr_region_count": int(p.get("ocr_region_count", 0)),
                },
            )
            for p in points
        ]
        self.client.upsert(collection_name=self.collection, points=structs, wait=True)
        return len(structs)

    def delete_document_points(self, workspace_id: uuid.UUID, document_id: uuid.UUID) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            collection_name=self.collection,
            points_selector=Filter(
                must=[
                    FieldCondition(key="workspace_id", match=MatchValue(value=str(workspace_id))),
                    FieldCondition(key="document_id", match=MatchValue(value=str(document_id))),
                ]
            ),
            wait=True,
        )

    def delete_point_ids(self, point_ids: list[str]) -> int:
        if not point_ids or not self.client.collection_exists(self.collection):
            return 0
        from qdrant_client.models import PointIdsList

        self.client.delete(
            collection_name=self.collection,
            points_selector=PointIdsList(points=point_ids),
            wait=True,
        )
        return len(point_ids)

    def list_workspace_point_ids(self, workspace_id: uuid.UUID) -> set[str]:
        if not self.client.collection_exists(self.collection):
            return set()
        ids: set[str] = set()
        offset = None
        flt = Filter(
            must=[FieldCondition(key="workspace_id", match=MatchValue(value=str(workspace_id)))]
        )
        while True:
            pts, next_offset = self.client.scroll(
                collection_name=self.collection,
                scroll_filter=flt,
                limit=256,
                offset=offset,
                with_payload=False,
                with_vectors=False,
            )
            for p in pts:
                ids.add(str(p.id))
            if next_offset is None:
                break
            offset = next_offset
        return ids
