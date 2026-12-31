from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RetrievedCandidate:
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
    dense_score: float | None = None
    bm25_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    dense_rank: int | None = None
    bm25_rank: int | None = None
    sources: list[str] = field(default_factory=list)
    citation_id: str | None = None
    ocr_meta: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "citation_id": self.citation_id,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_name": self.document_name,
            "page_number": self.page_number,
            "page_end": self.page_end,
            "section_heading": self.section_heading,
            "chunk_type": self.chunk_type,
            "extracted_text": self.extracted_text,
            "visibility": self.visibility,
            "owner_id": self.owner_id,
            "dense_score": round(self.dense_score, 4) if self.dense_score is not None else None,
            "bm25_score": round(self.bm25_score, 4) if self.bm25_score is not None else None,
            "rrf_score": round(self.rrf_score, 6) if self.rrf_score is not None else None,
            "rerank_score": round(self.rerank_score, 4) if self.rerank_score is not None else None,
            "dense_rank": self.dense_rank,
            "bm25_rank": self.bm25_rank,
            "sources": list(self.sources),
            "has_ocr_regions": bool(self.ocr_meta and self.ocr_meta.get("regions")),
        }
