from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

# Lightweight stopword set preserving policy/technical terms, numbers, IDs, dates
STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "of", "to", "in",
    "on", "at", "by", "for", "with", "as", "is", "are", "was", "were", "be", "been",
    "being", "it", "its", "this", "that", "these", "those", "from", "into", "about",
    "over", "under", "can", "will", "would", "shall", "should", "may", "might",
}

TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_\-\.]*")


@dataclass
class ParsedBlock:
    text: str
    page_number: int | None = None
    section_heading: str | None = None
    block_type: str = "text"  # text | table | list
    ocr_meta: dict[str, Any] | None = None


@dataclass
class ChunkRecord:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    workspace_id: uuid.UUID
    document_version: int
    document_name: str
    page_number: int | None
    page_end: int | None
    section_heading: str | None
    chunk_type: str
    extracted_text: str
    token_count: int
    content_hash: str
    bm25_tokens: list[str] = field(default_factory=list)
    ocr_meta: dict[str, Any] | None = None


def estimate_tokens(text: str) -> int:
    # Fast deterministic approximation (~1.3x words) avoiding heavyweight tokenizer downloads
    return max(1, int(len(text.split()) * 1.3)) if text.strip() else 0


def tokenize_for_bm25(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in TOKEN_PATTERN.findall(text.lower()):
        cleaned = raw.strip("._-")
        if not cleaned or cleaned in STOPWORDS:
            continue
        if len(cleaned) == 1 and not cleaned.isdigit():
            continue
        tokens.append(cleaned)
    return tokens


def stable_chunk_id(document_id: uuid.UUID, version: int, index: int, content_hash: str) -> uuid.UUID:
    seed = f"{document_id}:v{version}:{index}:{content_hash}"
    return uuid.uuid5(uuid.NAMESPACE_URL, seed)


def _split_long_text(text: str, max_words: int, overlap_words: int) -> list[str]:
    words = text.split()
    if len(words) <= max_words:
        return [text.strip()] if text.strip() else []
    parts: list[str] = []
    step = max(1, max_words - overlap_words)
    start = 0
    while start < len(words):
        end = min(len(words), start + max_words)
        parts.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start += step
    return parts


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _filter_ocr_meta_for_piece(ocr_meta: dict[str, Any] | None, piece_text: str) -> dict[str, Any] | None:
    """When splitting a single OCR block into multiple chunks, keep only matching regions."""
    if not ocr_meta:
        return None
    regions = ocr_meta.get("regions") or []
    if not regions:
        return ocr_meta
    compact_piece = _compact_alnum(piece_text)
    if not compact_piece:
        return {**ocr_meta, "regions": []}
    matched = [r for r in regions if _compact_alnum(str(r.get("text", ""))) in compact_piece]
    if not matched:
        # Fallback: word overlap for lines partially spanning chunk boundaries
        piece_words = {w for w in re.findall(r"[a-z0-9]{3,}", piece_text.lower())}
        matched = [
            r
            for r in regions
            if piece_words & {w for w in re.findall(r"[a-z0-9]{3,}", str(r.get("text", "")).lower())}
        ]
    return {**ocr_meta, "regions": matched}


def build_structure_aware_chunks(
    blocks: list[ParsedBlock],
    *,
    document_id: uuid.UUID,
    workspace_id: uuid.UUID,
    document_name: str,
    document_version: int = 1,
    chunk_size_tokens: int = 450,
    chunk_overlap_tokens: int = 60,
) -> list[ChunkRecord]:
    """Group parsed blocks into chunks respecting headings, page numbers, table integrity, and OCR metadata."""
    max_words = max(40, int(chunk_size_tokens / 1.3))
    overlap_words = max(0, min(max_words // 3, int(chunk_overlap_tokens / 1.3)))

    raw_chunks: list[tuple[str, int | None, int | None, str | None, str, dict[str, Any] | None]] = []
    buf_texts: list[str] = []
    buf_words = 0
    buf_page_start: int | None = None
    buf_page_end: int | None = None
    buf_heading: str | None = None
    buf_type = "text"
    buf_ocr_meta: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal buf_texts, buf_words, buf_page_start, buf_page_end, buf_type, buf_ocr_meta
        if not buf_texts:
            return
        combined = "\n\n".join(buf_texts).strip()
        if combined:
            raw_chunks.append((combined, buf_page_start, buf_page_end, buf_heading, buf_type, buf_ocr_meta))
        buf_texts = []
        buf_words = 0
        buf_page_start = None
        buf_page_end = None
        buf_type = "text"
        buf_ocr_meta = None

    for blk in blocks:
        text = blk.text.strip()
        if not text:
            continue
        heading = blk.section_heading or buf_heading
        words_in_blk = len(text.split())

        # Tables stay intact up to 2x chunk size rather than splitting carelessly
        if blk.block_type == "table":
            flush()
            if words_in_blk <= max_words * 2:
                raw_chunks.append((text, blk.page_number, blk.page_number, heading, "table", blk.ocr_meta))
            else:
                # Split oversized table by lines preserving header line
                lines = [ln for ln in text.splitlines() if ln.strip()]
                header = lines[0] if lines else ""
                acc: list[str] = []
                acc_w = 0
                for ln in lines[1:] or lines:
                    lw = len(ln.split())
                    if acc and acc_w + lw > max_words:
                        piece = "\n".join([header] + acc if header and lines[1:] else acc)
                        raw_chunks.append(
                            (piece, blk.page_number, blk.page_number, heading, "table", _filter_ocr_meta_for_piece(blk.ocr_meta, piece))
                        )
                        acc = []
                        acc_w = 0
                    acc.append(ln)
                    acc_w += lw
                if acc:
                    piece = "\n".join([header] + acc if header and lines[1:] else acc)
                    raw_chunks.append(
                        (piece, blk.page_number, blk.page_number, heading, "table", _filter_ocr_meta_for_piece(blk.ocr_meta, piece))
                    )
            buf_heading = heading
            continue

        # Flush on page change, section heading change, or digital<->OCR boundary
        if buf_texts and (
            (blk.section_heading and blk.section_heading != buf_heading)
            or (blk.page_number is not None and buf_page_end is not None and blk.page_number != buf_page_end)
            or ((blk.ocr_meta is not None) != (buf_ocr_meta is not None))
        ):
            flush()

        # If a single block exceeds max_words, flush buffer and split cleanly with overlap
        if words_in_blk > max_words:
            flush()
            for piece in _split_long_text(text, max_words, overlap_words):
                raw_chunks.append(
                    (piece, blk.page_number, blk.page_number, heading, blk.block_type, _filter_ocr_meta_for_piece(blk.ocr_meta, piece))
                )
            buf_heading = heading
            continue

        if buf_texts and buf_words + words_in_blk > max_words:
            prev_tail = " ".join(" ".join(buf_texts).split()[-overlap_words:]) if overlap_words > 0 else ""
            flush()
            if prev_tail:
                buf_texts.append(prev_tail)
                buf_words = len(prev_tail.split())

        if buf_page_start is None:
            buf_page_start = blk.page_number
        buf_page_end = blk.page_number if blk.page_number is not None else buf_page_end
        buf_heading = heading
        if blk.block_type == "list" and not buf_texts:
            buf_type = "list"
        if blk.ocr_meta is not None:
            if buf_ocr_meta is None:
                buf_ocr_meta = blk.ocr_meta
            else:
                buf_ocr_meta = {
                    **buf_ocr_meta,
                    "regions": list(buf_ocr_meta.get("regions") or []) + list(blk.ocr_meta.get("regions") or []),
                }
        buf_texts.append(text)
        buf_words += words_in_blk

    flush()

    records: list[ChunkRecord] = []
    for idx, (text, p_start, p_end, heading, ctype, ocr_meta) in enumerate(raw_chunks):
        prefix = f"Section: {heading}\n" if heading and not text.startswith(heading) else ""
        stored_text = f"{prefix}{text}".strip()
        chash = hashlib.sha256(stored_text.encode("utf-8")).hexdigest()
        records.append(
            ChunkRecord(
                chunk_id=stable_chunk_id(document_id, document_version, idx, chash),
                document_id=document_id,
                workspace_id=workspace_id,
                document_version=document_version,
                document_name=document_name,
                page_number=p_start,
                page_end=p_end,
                section_heading=heading,
                chunk_type=ctype,
                extracted_text=stored_text,
                token_count=estimate_tokens(stored_text),
                content_hash=chash,
                bm25_tokens=tokenize_for_bm25(stored_text),
                ocr_meta=ocr_meta,
            )
        )
    return records
