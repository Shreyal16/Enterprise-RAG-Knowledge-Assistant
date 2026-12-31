from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.rag.retrieval.types import RetrievedCandidate

CITATION_TAG_RE = re.compile(r"\[C(\d+)\]")

_EXCERPT_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
        "have", "has", "had", "not", "but", "into", "about", "after", "before",
        "what", "which", "when", "where", "who", "how", "why", "does", "did",
        "can", "could", "would", "should", "will", "there", "their", "they",
        "been", "also", "such", "some", "many", "much", "more", "most", "other",
        "than", "then", "them", "these", "those", "very", "only", "may", "must",
        "include", "including", "based", "using", "used", "data",
    }
)

ABSTENTION_MARKERS = (
    "insufficient evidence in the knowledge base",
    "not enough evidence",
    "cannot answer based on the provided",
    "no relevant information in the",
    "does not contain information about",
    "cannot find sufficient evidence",
)


@dataclass
class ValidatedCitationResult:
    cleaned_answer: str
    citations: list[dict]
    invalid_citation_ids: list[str]
    abstained: bool


def _compact_alnum(text: str) -> str:
    """Unicode-NFKC normalize and strip non-alphanumerics for space-insensitive matching."""
    norm = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"[^a-z0-9]+", "", norm)


def _content_keywords(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKC", text).lower()
    tokens = re.findall(r"[a-z0-9]{3,}", norm)
    return {t for t in tokens if t not in _EXCERPT_STOPWORDS}


def _truncate_word_boundary(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit(" ", 1)[0] + "…"


def _select_excerpt(
    text: str,
    max_chars: int = 260,
    query: str = "",
    answer: str = "",
) -> str:
    """Pick the most relevant contiguous passage within a chunk.

    Handles PDFs with missing spaces (e.g. `PerformanceIssues`) and fullwidth
    punctuation by scoring candidate windows with both word overlap and
    compact (whitespace/punctuation-stripped) keyword matching.
    """
    cleaned = " ".join(unicodedata.normalize("NFKC", text).split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned

    q_kw = _content_keywords(query)
    a_kw = _content_keywords(answer) - q_kw
    if not q_kw and not a_kw:
        return _truncate_word_boundary(cleaned, max_chars)

    # Split into sentence/clause anchors while keeping original offsets
    anchors: list[int] = [0]
    for m in re.finditer(r"(?:[.!?;]\s+|\s+-\s+|\s+•\s+)", cleaned):
        if m.end() < len(cleaned):
            anchors.append(m.end())
    # Also step through with a sliding window so long spaceless runs can still center cleanly
    step = max(80, max_chars // 2)
    for pos in range(step, max(1, len(cleaned) - max_chars // 3), step):
        anchors.append(pos)

    best_score = 0.0
    best_start = 0
    for start in sorted(set(anchors)):
        # Snap sliding start forward to next space if we landed mid-word (unless no space nearby)
        if start > 0 and cleaned[start - 1] != " ":
            next_sp = cleaned.find(" ", start, start + 24)
            if next_sp != -1:
                start = next_sp + 1
        window = cleaned[start : start + max_chars]
        if not window:
            continue
        win_words = _content_keywords(window)
        win_compact = _compact_alnum(window)

        score = 0.0
        for kw in q_kw:
            if kw in win_words:
                score += 3.0
            elif len(kw) >= 4 and kw in win_compact:
                score += 2.5
        for kw in a_kw:
            if kw in win_words:
                score += 1.0
            elif len(kw) >= 4 and kw in win_compact:
                score += 0.8

        # Slight preference for windows where a query keyword appears near the start
        if score > 0 and q_kw:
            head_compact = _compact_alnum(window[:80])
            if any(kw in head_compact for kw in q_kw if len(kw) >= 4):
                score += 0.4

        if score > best_score:
            best_score = score
            best_start = start

    if best_score <= 0:
        return _truncate_word_boundary(cleaned, max_chars)

    snippet = cleaned[best_start : best_start + max_chars]
    if best_start + max_chars < len(cleaned):
        snippet = snippet.rsplit(" ", 1)[0] + "…"
    if best_start > 0:
        snippet = "…" + snippet
    return snippet


def is_abstention_text(answer: str) -> bool:
    low = answer.lower().strip()
    return any(marker in low for marker in ABSTENTION_MARKERS)


def _select_ocr_highlight(
    ocr_meta: dict | None,
    *,
    page_number: int | None,
    query: str,
    answer: str,
    quoted_excerpt: str,
) -> tuple[str, dict | None]:
    """Return (highlight_strategy, ocr_highlight_payload) for a citation.

    Strategies:
      - 'text_layer': digital PDF / non-OCR source (use PDF.js text-layer matching).
      - 'ocr_bbox': scanned/OCR page with matched bounding-box regions.
      - 'unavailable': OCR ran without coordinates (honestly report instead of pretending).
    """
    if not ocr_meta:
        return "text_layer", None

    regions = ocr_meta.get("regions") or []
    img_w = ocr_meta.get("image_width")
    img_h = ocr_meta.get("image_height")
    if not regions or not img_w or not img_h:
        return (
            "unavailable",
            {
                "available": False,
                "engine": ocr_meta.get("engine"),
                "reason": "OCR bounding-box coordinates were not recorded for this page.",
            },
        )

    q_kw = _content_keywords(query)
    a_kw = _content_keywords(answer) - q_kw
    e_compact = _compact_alnum(quoted_excerpt.replace("…", ""))

    # Compute in-chunk document frequency so ubiquitous topic words (e.g. "mining"
    # appearing on every line of a data-mining paper) don't over-highlight the whole page.
    total_regions = max(1, len(regions))
    region_data: list[tuple[int, dict, set[str], str]] = []
    kw_df: dict[str, int] = {}
    all_kw = q_kw | a_kw
    for idx, region in enumerate(regions):
        r_text = str(region.get("text") or "")
        if not r_text.strip():
            continue
        r_words = _content_keywords(r_text)
        r_compact = _compact_alnum(r_text)
        region_data.append((idx, region, r_words, r_compact))
        for kw in all_kw:
            if kw in r_words or (len(kw) >= 6 and kw in r_compact):
                kw_df[kw] = kw_df.get(kw, 0) + 1

    def _idf_weight(kw: str) -> float:
        df = kw_df.get(kw, 0)
        if df <= 0:
            return 0.0
        # Smooth IDF: rare keywords ~1.0, words in >50% of lines ~0.35
        import math

        return 1.0 / (1.0 + math.log(1.0 + (df / total_regions) * 3.0))

    scored: list[tuple[int, float, dict]] = []
    for idx, region, r_words, r_compact in region_data:
        score = 0.0
        for kw in q_kw:
            w = _idf_weight(kw)
            if kw in r_words:
                score += 3.0 * w
            elif len(kw) >= 6 and kw in r_compact:
                score += 2.5 * w
        for kw in a_kw:
            w = _idf_weight(kw)
            if kw in r_words:
                score += 1.6 * w
            elif len(kw) >= 6 and kw in r_compact:
                score += 1.3 * w
        if e_compact and len(r_compact) >= 12 and r_compact in e_compact:
            score += 0.6
        scored.append((idx, score, region))

    max_score = max((item[1] for item in scored), default=0.0)
    # Keep high-signal regions relative to the strongest match on the page
    # (prevents generic 1-word matches on unrelated sections while preserving multi-line passages).
    cutoff = max(1.2, max_score * 0.30) if len(scored) >= 6 else 1.0
    chosen = [item for item in scored if item[1] >= cutoff]
    if not chosen:
        positive = sorted((item for item in scored if item[1] > 0), key=lambda x: x[1], reverse=True)
        chosen = sorted(positive[:6], key=lambda x: x[0])
    if not chosen and e_compact:
        chosen = [
            item
            for item in scored
            if len(_compact_alnum(str(item[2].get("text") or ""))) >= 6
            and _compact_alnum(str(item[2].get("text") or "")) in e_compact
        ]
    chosen.sort(key=lambda x: x[0])

    # Cap pathological full-page matches while preserving multi-line/multi-region citations
    if len(chosen) > 20:
        top_ids = {item[0] for item in sorted(chosen, key=lambda x: x[1], reverse=True)[:20]}
        chosen = [item for item in chosen if item[0] in top_ids]

    return (
        "ocr_bbox",
        {
            "available": len(chosen) > 0,
            "engine": ocr_meta.get("engine", "rapidocr"),
            "page_number": ocr_meta.get("page_number") or page_number,
            "image_width": int(img_w),
            "image_height": int(img_h),
            "render_scale": float(ocr_meta.get("render_scale", 2.0)),
            "page_rotation": int(ocr_meta.get("page_rotation", 0)) % 360,
            "coord_space": ocr_meta.get("coord_space", "image_pixels_top_left"),
            "regions": [
                {
                    "text": r.get("text", ""),
                    "confidence": r.get("confidence", 0.0),
                    "polygon": r.get("polygon", []),
                    "bbox": r.get("bbox", []),
                }
                for _idx, _sc, r in chosen
            ],
        },
    )


def validate_and_build_citations(
    answer: str,
    evidence: list[RetrievedCandidate],
    *,
    query: str = "",
) -> ValidatedCitationResult:
    """Backend-enforced citation verification against actual retrieved chunks.

    - Strips any fabricated [C#] tags that do not correspond to retrieved evidence.
    - Maps verified tags strictly to canonical chunk_id, document_id, document_name, page_number, and excerpt.
    - Selects the excerpt window most relevant to `query` / `answer`.
    - Attaches matched OCR bounding-box regions for scanned PDF citations.
    - Detects explicit abstentions cleanly.
    """
    evidence_map = {c.citation_id: c for c in evidence if c.citation_id}
    invalid_ids: list[str] = []
    used_valid_ids: list[str] = []

    def _replace_tag(match: re.Match[str]) -> str:
        cid = f"C{match.group(1)}"
        if cid in evidence_map:
            if cid not in used_valid_ids:
                used_valid_ids.append(cid)
            return f"[{cid}]"
        if cid not in invalid_ids:
            invalid_ids.append(cid)
        return ""

    cleaned = CITATION_TAG_RE.sub(_replace_tag, answer)
    cleaned = re.sub(r" {2,}", " ", cleaned).strip()

    abstained = len(evidence) == 0 or is_abstention_text(cleaned)

    citations: list[dict] = []
    if not abstained:
        for cid in used_valid_ids:
            c = evidence_map[cid]
            excerpt = _select_excerpt(
                c.extracted_text,
                query=query,
                answer=cleaned,
            )
            strategy, ocr_highlight = _select_ocr_highlight(
                c.ocr_meta,
                page_number=c.page_number,
                query=query,
                answer=cleaned,
                quoted_excerpt=excerpt,
            )
            citations.append(
                {
                    "citation_id": cid,
                    "document_id": c.document_id,
                    "document_name": c.document_name,
                    "chunk_id": c.chunk_id,
                    "page_number": c.page_number,
                    "section_heading": c.section_heading,
                    "rerank_score": round(c.rerank_score, 4) if c.rerank_score is not None else None,
                    "quoted_excerpt": excerpt,
                    "highlight_strategy": strategy,
                    "ocr_highlight": ocr_highlight,
                }
            )

    return ValidatedCitationResult(
        cleaned_answer=cleaned,
        citations=citations,
        invalid_citation_ids=invalid_ids,
        abstained=abstained,
    )
