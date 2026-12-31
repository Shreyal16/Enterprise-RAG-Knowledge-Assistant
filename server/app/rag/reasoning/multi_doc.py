from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.ingestion.chunker import estimate_tokens
from app.models.document import Document
from app.rag.generation.prompt_builder import GROUNDED_SYSTEM_PROMPT
from app.rag.retrieval.pipeline import RetrievalConfig, run_hybrid_retrieval
from app.rag.retrieval.types import RetrievedCandidate

logger = logging.getLogger(__name__)

_COMPARE_PATTERNS = re.compile(
    r"\b("
    r"compare|comparison|contrast|differ|differences?|changed?|changes|"
    r"between\s+.+\s+and|vs\.?|versus|across\s+(?:all|multiple|the|these|both)|"
    r"contradict(?:ion|ions|ory|s)?|conflict(?:s|ing)?|inconsistenc(?:y|ies)|discrepanc(?:y|ies)|"
    r"synthesize|synthesis|combine|all\s+(?:documents|papers|handbooks|policies|reports|specs)|"
    r"multiple\s+(?:documents|papers|handbooks|policies)|"
    r"versions?|20\d{2}\s*(?:,|and|vs\.?|to|-)\s*20\d{2}"
    r")\b",
    re.IGNORECASE,
)

_CONFLICT_PATTERNS = re.compile(
    r"\b(contradict(?:ion|ions|ory|s)?|conflict(?:s|ing)?|inconsistenc(?:y|ies)|discrepanc(?:y|ies)|disagree)\b",
    re.IGNORECASE,
)

_DIFF_PATTERNS = re.compile(
    r"\b(changed?|changes|diff|difference|differences|updated?|version|versions|v\d+\s+(?:and|vs\.?|to)\s+v\d+)\b",
    re.IGNORECASE,
)

_SYNTH_PATTERNS = re.compile(
    r"\b(synthesize|synthesis|summarize\s+.+(?:papers|documents|reports|handbooks)|most\s+important\s+findings|across\s+(?:all|multiple|these))\b",
    re.IGNORECASE,
)

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_FULL_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_VERSION_RE = re.compile(r"\bv(\d+(?:\.\d+)?)\b", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")

_VALUE_RE = re.compile(
    r"(\$?\d+(?:,\d{3})*(?:\.\d+)?)\s*(days?|weeks?|months?|years?|hours?|minutes?|seconds?|usd|dollars?|%|percent|psi|mb|gb|pages?)?",
    re.IGNORECASE,
)

# Canonical semantic metrics — prevents pairing unrelated policies that share generic units (e.g. "days")
_METRIC_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("parental_leave", "Parental Leave", re.compile(r"\b(parental|maternity|paternity)\s+leave\b", re.I)),
    ("carryover_limit", "Carryover Limit", re.compile(r"\bcarry\s*-?\s*over\b", re.I)),
    ("bereavement_leave", "Bereavement Leave", re.compile(r"\bbereavement\b", re.I)),
    ("sick_leave", "Sick Leave", re.compile(r"\bsick\s+leave\b", re.I)),
    ("sabbatical_leave", "Sabbatical Leave", re.compile(r"\bsabbatical\b", re.I)),
    ("annual_vacation_leave", "Annual Vacation Leave", re.compile(r"\b(vacation|annual\s+leave|pto|paid\s+time\s+off|annual\s+paid\s+leave)\b", re.I)),
    ("notice_period", "Notice Period", re.compile(r"\bnotice\s+period\b", re.I)),
    ("probation_period", "Probation Period", re.compile(r"\bprobation(?:ary)?\s+period\b", re.I)),
    ("meal_reimbursement", "Meal Reimbursement Cap", re.compile(r"\bmeal(?:s)?\s+(?:reimbursement|allowance|cap|limit)\b", re.I)),
    ("hotel_cap", "Hotel Reimbursement Cap", re.compile(r"\b(hotel|lodging)\s+(?:cap|limit|allowance|rate|reimbursement)\b", re.I)),
    ("flight_approval", "Flight Approval Threshold", re.compile(r"\bflight(?:s)?\b", re.I)),
    ("equipment_budget", "Equipment / Laptop Allowance", re.compile(r"\b(laptop|equipment)\s+(?:budget|allowance|limit)\b", re.I)),
    ("receipt_threshold", "Receipt Requirement Threshold", re.compile(r"\breceipt(?:s)?\s+(?:required|threshold|over|above)\b", re.I)),
    ("api_timeout", "API / Request Timeout", re.compile(r"\b(timeout|time-out)\b", re.I)),
    ("retry_limit", "Retry Limit", re.compile(r"\bretr(?:y|ies)\b", re.I)),
    ("session_expiry", "Session / Token Expiry", re.compile(r"\b(session|token)\s+(?:expir|ttl|lifetime|duration)\w*\b", re.I)),
    ("retention_period", "Data Retention Period", re.compile(r"\b(retention|archive[d]?|retained)\b", re.I)),
    ("remediation_window", "Remediation Window", re.compile(r"\bremediat(?:e|ed|ion)\b", re.I)),
    ("valve_pressure", "Valve Pressure Limit", re.compile(r"\b(valve\s+pressure|pressure\s+limit)\b", re.I)),
    ("password_length", "Minimum Password Length", re.compile(r"\bpassword\b", re.I)),
    ("remote_work_days", "Remote Work Allowance", re.compile(r"\b(remote\s+work|work\s+from\s+home|wfh|telework)\b", re.I)),
]

# Generic units and filler words that must NEVER define metric equivalence
_UNIT_WORDS = frozenset(
    {
        "day", "days", "week", "weeks", "month", "months", "year", "years",
        "hour", "hours", "minute", "minutes", "second", "seconds",
        "usd", "dollar", "dollars", "percent", "percentage", "psi",
        "mb", "gb", "tb", "page", "pages", "time", "times",
    }
)


@dataclass
class MultiDocPlan:
    is_multi_doc: bool
    intent: str  # single | comparison | conflict_detection | version_diff | synthesis
    subqueries: list[str] = field(default_factory=list)
    years_mentioned: list[str] = field(default_factory=list)
    target_document_ids: list[uuid.UUID] = field(default_factory=list)
    target_document_names: list[str] = field(default_factory=list)
    requested_document_names: list[str] = field(default_factory=list)
    missing_years: list[str] = field(default_factory=list)
    unindexed_document_names: list[str] = field(default_factory=list)
    available_document_count: int = 0
    indexed_document_count: int = 0
    inaccessible_requested_count: int = 0
    explicit_scope_used: bool = False


@dataclass
class MetricClaim:
    metric_key: str
    metric_label: str
    entity: str | None
    value: str
    num_norm: str
    unit_norm: str
    effective_period: str | None
    document_id: str
    document_name: str
    page_number: int | None
    citation_id: str | None
    evidence_excerpt: str


@dataclass
class NumericDifference:
    metric_key: str
    topic_term: str
    classification: str  # version_change | potential_contradiction
    effective_periods: list[str]
    values_by_doc: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_key": self.metric_key,
            "topic_term": self.topic_term,
            "classification": self.classification,
            "effective_periods": self.effective_periods,
            "values_by_doc": self.values_by_doc,
        }


@dataclass
class MultiDocRetrievalResult:
    plan: MultiDocPlan
    selected_context: list[RetrievedCandidate]
    evidence_by_document: dict[str, list[dict[str, Any]]]
    covered_document_ids: list[str]
    covered_document_names: list[str]
    accessible_document_count: int
    uncovered_document_names: list[str]
    coverage_complete: bool
    potential_conflicts: list[NumericDifference]
    bm25_meta: dict[str, Any]
    reranker_device: str
    reranker_reason: str
    timings_ms: dict[str, float]
    recommended_num_ctx: int

    def build_coverage_report(
        self,
        *,
        supported_doc_names: list[str] | None = None,
    ) -> dict[str, Any]:
        """Distinguish requested, available, indexed, retrieved, and actually supported documents."""
        supported = sorted(set(supported_doc_names or []))
        retrieved = sorted(set(self.covered_document_names))
        requested = sorted(set(self.plan.requested_document_names))
        # Mark complete ONLY when every target indexed doc is BOTH retrieved AND supported,
        # and no requested years/docs are missing, unindexed, or inaccessible.
        target_set = set(self.plan.target_document_names)
        all_targets_retrieved = target_set.issubset(set(retrieved)) and len(target_set) > 0
        all_targets_supported = target_set.issubset(set(supported)) and len(target_set) > 0
        no_gaps = (
            not self.plan.missing_years
            and not self.plan.unindexed_document_names
            and self.plan.inaccessible_requested_count == 0
            and not self.uncovered_document_names
        )
        is_complete = bool(
            all_targets_retrieved
            and (all_targets_supported if supported_doc_names is not None else True)
            and no_gaps
        )
        return {
            "requested_documents": requested,
            "missing_years": list(self.plan.missing_years),
            "inaccessible_requested_count": self.plan.inaccessible_requested_count,
            "available_count": self.plan.available_document_count,
            "indexed_count": self.plan.indexed_document_count,
            "unindexed_documents": list(self.plan.unindexed_document_names),
            "retrieved_documents": retrieved,
            "not_retrieved_documents": list(self.uncovered_document_names),
            "supported_documents": supported,
            "unsupported_retrieved_documents": sorted(set(retrieved) - set(supported)) if supported_doc_names is not None else [],
            "coverage_complete": is_complete,
            "explicit_scope_used": self.plan.explicit_scope_used,
        }

    def to_meta_dict(self, *, supported_doc_names: list[str] | None = None) -> dict[str, Any]:
        coverage = self.build_coverage_report(supported_doc_names=supported_doc_names)
        return {
            "enabled": True,
            "intent": self.plan.intent,
            "subqueries": self.plan.subqueries,
            "years_mentioned": self.plan.years_mentioned,
            "covered_document_ids": self.covered_document_ids,
            "covered_document_names": self.covered_document_names,
            "accessible_document_count": self.accessible_document_count,
            "uncovered_document_names": self.uncovered_document_names,
            "coverage_complete": coverage["coverage_complete"],
            "coverage": coverage,
            "potential_numeric_differences": [c.to_dict() for c in self.potential_conflicts],
            # Backwards-compatible alias kept clean for any existing client code
            "potential_conflicts": [c.to_dict() for c in self.potential_conflicts],
            "evidence_by_document": self.evidence_by_document,
            "recommended_num_ctx": self.recommended_num_ctx,
        }


def list_accessible_workspace_documents(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    document_ids: list[uuid.UUID] | None = None,
    indexed_only: bool = False,
) -> tuple[list[Document], int]:
    """Return (authorized_documents, inaccessible_requested_count).

    NEVER returns restricted documents belonging to other users to non-admins,
    even if their exact document UUID is supplied in `document_ids`.
    """
    stmt = select(Document).where(Document.workspace_id == workspace_id)
    if indexed_only:
        stmt = stmt.where(Document.status == "INDEXED")
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))

    rows = list(db.scalars(stmt.order_by(Document.filename.asc())).all())
    if role == "admin":
        authorized = rows
    else:
        authorized = [d for d in rows if d.visibility == "workspace" or d.owner_id == user_id]

    inaccessible_requested = 0
    if document_ids:
        auth_ids = {d.id for d in authorized}
        inaccessible_requested = len([did for did in set(document_ids) if did not in auth_ids])
    return authorized, inaccessible_requested


def list_accessible_indexed_documents(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    document_ids: list[uuid.UUID] | None = None,
) -> list[Document]:
    docs, _ = list_accessible_workspace_documents(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        document_ids=document_ids,
        indexed_only=True,
    )
    return docs


def detect_multi_doc_intent(
    query: str,
    *,
    mode: str = "auto",
    explicit_doc_count: int = 0,
) -> str:
    """Return 'single' | 'comparison' | 'conflict_detection' | 'version_diff' | 'synthesis'."""
    norm_mode = (mode or "auto").lower().strip()
    if norm_mode == "single":
        return "single"

    has_conflict = bool(_CONFLICT_PATTERNS.search(query))
    has_diff = bool(_DIFF_PATTERNS.search(query))
    has_synth = bool(_SYNTH_PATTERNS.search(query))
    has_compare = bool(_COMPARE_PATTERNS.search(query))
    years = sorted(set(_YEAR_RE.findall(query)))

    if has_conflict:
        return "conflict_detection"
    if has_diff and (len(years) >= 2 or explicit_doc_count >= 2 or "version" in query.lower() or "between" in query.lower()):
        return "version_diff"
    if has_synth:
        return "synthesis"
    if has_compare or len(years) >= 2 or explicit_doc_count >= 2:
        return "comparison"
    if norm_mode == "multi":
        return "comparison"
    return "single"


def _extract_topic_core(query: str) -> str:
    cleaned = re.sub(
        r"\b(compare|comparison|contrast|identify|every|significant|changes?|changed|"
        r"differences?|between|contradictions?|conflicts?|inconsistencies|discrepancies|"
        r"summarize|synthesize|most|important|findings|from|across|all|multiple|both|two|three|four|five)\b",
        " ",
        query,
        flags=re.IGNORECASE,
    )
    cleaned = _YEAR_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.?;:-")
    return cleaned if len(cleaned) >= 4 else query.strip()


def build_multi_doc_plan(
    query: str,
    accessible_indexed_docs: list[Document],
    *,
    mode: str = "auto",
    explicit_doc_ids: list[uuid.UUID] | None = None,
    all_accessible_docs: list[Document] | None = None,
    inaccessible_requested_count: int = 0,
) -> MultiDocPlan:
    explicit_count = len(explicit_doc_ids) if explicit_doc_ids else 0
    intent = detect_multi_doc_intent(query, mode=mode, explicit_doc_count=explicit_count)
    if intent == "single":
        return MultiDocPlan(is_multi_doc=False, intent="single")

    available_docs = all_accessible_docs if all_accessible_docs is not None else accessible_indexed_docs
    unindexed_names = sorted(d.filename for d in available_docs if d.status != "INDEXED")

    years = sorted(set(_YEAR_RE.findall(query)))
    topic = _extract_topic_core(query)

    matched_docs: list[Document] = []
    missing_years: list[str] = []
    requested_names: list[str] = []

    if explicit_doc_ids:
        id_set = set(explicit_doc_ids)
        matched_docs = [d for d in accessible_indexed_docs if d.id in id_set]
        requested_names = sorted(d.filename for d in available_docs if d.id in id_set)
    else:
        q_low = query.lower()
        q_words_stem = {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", q_low) if w not in {"the", "and", "for", "with", "from", "are", "compare", "identify", "all"}}
        both_matched: list[Document] = []
        year_only_matched: list[Document] = []
        name_only_matched: list[Document] = []
        for doc in accessible_indexed_docs:
            name_low = doc.filename.lower()
            stem = name_low.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
            stem_words = {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", stem)}
            year_hit = any(yr in name_low for yr in years)
            name_hit = stem in q_low or name_low in q_low
            topic_hit = bool(stem_words & q_words_stem)
            if year_hit and (name_hit or topic_hit):
                both_matched.append(doc)
            elif name_hit:
                name_only_matched.append(doc)
            elif year_hit:
                year_only_matched.append(doc)

        if both_matched:
            matched_docs = both_matched
        elif name_only_matched:
            matched_docs = name_only_matched
        else:
            matched_docs = year_only_matched

        if years:
            for yr in years:
                if not any(yr in d.filename for d in available_docs):
                    missing_years.append(yr)
        if matched_docs:
            requested_names = sorted(d.filename for d in matched_docs)
        else:
            matched_docs = list(accessible_indexed_docs)
            requested_names = sorted(d.filename for d in accessible_indexed_docs)

    subqueries: list[str] = []
    if len(years) >= 2:
        for yr in years[:5]:
            subqueries.append(f"{topic} {yr}".strip())
    elif 2 <= len(matched_docs) <= 5:
        for doc in matched_docs:
            clean_name = doc.filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
            subqueries.append(f"{topic} {clean_name}".strip())
    else:
        subqueries.append(query.strip())
        if topic.lower() != query.strip().lower():
            subqueries.append(topic)

    seen_sq: set[str] = set()
    uniq_sq: list[str] = []
    for sq in subqueries:
        low = sq.lower()
        if low and low not in seen_sq:
            seen_sq.add(low)
            uniq_sq.append(sq)

    return MultiDocPlan(
        is_multi_doc=True,
        intent=intent,
        subqueries=uniq_sq[:5],
        years_mentioned=years,
        target_document_ids=[d.id for d in matched_docs],
        target_document_names=[d.filename for d in matched_docs],
        requested_document_names=requested_names,
        missing_years=missing_years,
        unindexed_document_names=unindexed_names,
        available_document_count=len(available_docs),
        indexed_document_count=len(accessible_indexed_docs),
        inaccessible_requested_count=inaccessible_requested_count,
        explicit_scope_used=bool(explicit_doc_ids),
    )


def _select_balanced_evidence(
    candidates_by_doc: dict[str, list[RetrievedCandidate]],
    *,
    max_total_chunks: int = 8,
    max_per_doc: int = 3,
    token_budget: int = 2400,
) -> list[RetrievedCandidate]:
    selected: list[RetrievedCandidate] = []
    seen_hashes: set[str] = set()
    used_tokens = 0
    per_doc_used: dict[str, int] = {doc_id: 0 for doc_id in candidates_by_doc}

    doc_order = sorted(
        candidates_by_doc.keys(),
        key=lambda did: max(
            (
                (c.rerank_score if c.rerank_score is not None else -999.0),
                (c.rrf_score if c.rrf_score is not None else 0.0),
            )
            for c in candidates_by_doc[did]
        ),
        reverse=True,
    )

    for _round in range(max_per_doc):
        added_this_round = False
        for doc_id in doc_order:
            if len(selected) >= max_total_chunks:
                break
            if per_doc_used.get(doc_id, 0) >= max_per_doc:
                continue
            for cand in candidates_by_doc[doc_id]:
                if cand.content_hash in seen_hashes:
                    continue
                toks = estimate_tokens(cand.extracted_text)
                if selected and used_tokens + toks > token_budget:
                    continue
                selected.append(cand)
                seen_hashes.add(cand.content_hash)
                per_doc_used[doc_id] = per_doc_used.get(doc_id, 0) + 1
                used_tokens += toks
                added_this_round = True
                break
        if len(selected) >= max_total_chunks or not added_this_round:
            break

    selected.sort(key=lambda c: (c.document_name.lower(), c.page_number or 0))
    for idx, cand in enumerate(selected, start=1):
        cand.citation_id = f"C{idx}"
    return selected


def _extract_effective_period(sentence: str, doc_name: str, full_text: str) -> str | None:
    """Extract effective date/year/version from sentence, doc text header, or filename."""
    for src in (sentence, full_text[:200], doc_name):
        m_date = _FULL_DATE_RE.search(src)
        if m_date:
            return m_date.group(1)
    for src in (sentence, doc_name, full_text[:120]):
        m_ver = _VERSION_RE.search(src)
        if m_ver:
            return f"v{m_ver.group(1)}"
    for src in (sentence, doc_name):
        m_yr = _YEAR_RE.search(src)
        if m_yr:
            return m_yr.group(1)
    return None


def _identify_metric(sentence: str) -> tuple[str | None, str | None]:
    """Identify the underlying semantic metric of a sentence; never return bare generic units."""
    for key, label, pattern in _METRIC_RULES:
        if pattern.search(sentence):
            return key, label
    return None, None


def _extract_entity(sentence: str) -> str | None:
    low = sentence.lower()
    for ent in ("full-time", "part-time", "contractor", "executive", "board", "intern", "domestic", "international", "customer", "employee"):
        if ent in low:
            return ent
    return None


def extract_metric_claims(evidence: list[RetrievedCandidate]) -> list[MetricClaim]:
    """Extract structured (metric, entity, value, unit, effective_period, excerpt) claims."""
    claims: list[MetricClaim] = []
    for cand in evidence:
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cand.extracted_text) if s.strip()]
        for sent in sentences:
            metric_key, metric_label = _identify_metric(sent)
            if not metric_key or not metric_label:
                continue
            period = _extract_effective_period(sent, cand.document_name, cand.extracted_text)
            entity = _extract_entity(sent)
            for m in _VALUE_RE.finditer(sent):
                raw_num, raw_unit = m.group(1), (m.group(2) or "").lower().strip()
                if not raw_unit:
                    if not raw_num.startswith("$"):
                        continue
                    raw_unit = "usd"
                # Never treat calendar years as numeric policy metrics
                if raw_num.isdigit() and 2000 <= int(raw_num) <= 2035 and raw_unit in {"year", "years"}:
                    continue
                unit_norm = raw_unit.rstrip("s") if raw_unit not in {"psi", "usd"} else raw_unit
                if unit_norm == "dollar":
                    unit_norm = "usd"
                if unit_norm == "percent":
                    unit_norm = "%"
                num_norm = raw_num.lstrip("$").replace(",", "")
                # Skip bare years embedded without unit label mismatch (e.g. "in 2026")
                if raw_num.isdigit() and 2000 <= int(raw_num) <= 2035 and unit_norm == "usd" and not raw_num.startswith("$"):
                    continue
                excerpt = sent if len(sent) <= 220 else sent[:220].rsplit(" ", 1)[0] + "…"
                claims.append(
                    MetricClaim(
                        metric_key=metric_key,
                        metric_label=metric_label,
                        entity=entity,
                        value=f"{raw_num} {raw_unit}".strip(),
                        num_norm=num_norm,
                        unit_norm=unit_norm,
                        effective_period=period,
                        document_id=cand.document_id,
                        document_name=cand.document_name,
                        page_number=cand.page_number,
                        citation_id=cand.citation_id,
                        evidence_excerpt=excerpt,
                    )
                )
    return claims


def detect_potential_numeric_differences(evidence: list[RetrievedCandidate]) -> list[NumericDifference]:
    """Compare ONLY semantically equivalent metrics (same metric_key, compatible unit & entity).

    Distinguishes:
      - 'version_change': values differ across distinct effective periods/versions (e.g. 2024 vs 2025, v1 vs v2).
      - 'potential_contradiction': values differ in the SAME period or when period is concurrent/unspecified.

    Never pairs unrelated metrics merely because they share generic units like 'days' or 'percent'.
    """
    if len({c.document_id for c in evidence}) < 2:
        return []

    claims = extract_metric_claims(evidence)
    grouped: dict[tuple[str, str, str], list[MetricClaim]] = {}
    for cl in claims:
        # Group strictly by semantic metric + unit + entity scope
        key = (cl.metric_key, cl.unit_norm, cl.entity or "general")
        grouped.setdefault(key, []).append(cl)

    diffs: list[NumericDifference] = []
    seen_sigs: set[tuple[str, tuple[str, ...]]] = set()

    for (metric_key, unit_norm, _entity), group in grouped.items():
        distinct_docs = {cl.document_id for cl in group}
        if len(distinct_docs) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a.document_id == b.document_id:
                    continue
                if a.num_norm == b.num_norm:
                    continue
                # Distinguish version/date evolution from simultaneous contradiction
                if a.effective_period and b.effective_period and a.effective_period != b.effective_period:
                    classification = "version_change"
                else:
                    classification = "potential_contradiction"

                vals = sorted(
                    [
                        {
                            "document_name": a.document_name,
                            "page_number": a.page_number,
                            "citation_id": a.citation_id,
                            "value": a.value,
                            "effective_period": a.effective_period,
                            "evidence_excerpt": a.evidence_excerpt,
                        },
                        {
                            "document_name": b.document_name,
                            "page_number": b.page_number,
                            "citation_id": b.citation_id,
                            "value": b.value,
                            "effective_period": b.effective_period,
                            "evidence_excerpt": b.evidence_excerpt,
                        },
                    ],
                    key=lambda x: ((x["effective_period"] or ""), x["document_name"].lower()),
                )
                sig = (metric_key, tuple(f"{v['document_name']}:{v['value']}" for v in vals))
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                periods = sorted({p for p in (a.effective_period, b.effective_period) if p})
                diffs.append(
                    NumericDifference(
                        metric_key=metric_key,
                        topic_term=f"{a.metric_label} ({unit_norm})",
                        classification=classification,
                        effective_periods=periods,
                        values_by_doc=vals,
                    )
                )
                if len(diffs) >= 8:
                    return diffs
    return diffs


# Backwards-compatible alias
detect_potential_conflicts = detect_potential_numeric_differences


def run_multi_doc_retrieval(
    db: Session,
    *,
    query: str,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    plan: MultiDocPlan,
    accessible_docs: list[Document],
    rerank_enabled: bool = True,
    max_total_chunks: int = 8,
    max_per_doc: int = 3,
    settings: Settings | None = None,
) -> MultiDocRetrievalResult:
    cfg = settings or get_settings()
    candidates_by_doc: dict[str, list[RetrievedCandidate]] = {}
    seen_chunk_best: dict[str, RetrievedCandidate] = {}
    timings_agg: dict[str, float] = {"dense": 0.0, "bm25": 0.0, "rrf": 0.0, "rerank_total": 0.0, "total": 0.0}
    last_bm25_meta: dict[str, Any] = {}
    last_rr_device = "disabled"
    last_rr_reason = ""

    target_docs = [d for d in accessible_docs if d.id in set(plan.target_document_ids)]
    per_doc_passes = len(target_docs) if 2 <= len(target_docs) <= 6 else 0

    if per_doc_passes > 0:
        for idx, doc in enumerate(target_docs):
            doc_low = doc.filename.lower()
            matched_sq = next(
                (
                    sq
                    for sq in plan.subqueries
                    if any(tok in doc_low for tok in re.findall(r"20\d{2}", sq))
                    or doc_low.rsplit(".", 1)[0].replace("_", " ").replace("-", " ") in sq.lower()
                ),
                plan.subqueries[idx % len(plan.subqueries)] if plan.subqueries else query,
            )
            res = run_hybrid_retrieval(
                db,
                query=matched_sq,
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                config=RetrievalConfig(
                    rerank_enabled=rerank_enabled,
                    final_context_count=max_per_doc,
                    document_ids=[doc.id],
                    min_rerank_score_threshold=-6.0,
                    context_token_budget=1800,
                ),
                settings=cfg,
            )
            last_bm25_meta = res.bm25_meta
            last_rr_device = res.reranker_device
            last_rr_reason = res.reranker_reason
            for k in timings_agg:
                timings_agg[k] = round(timings_agg[k] + res.timings_ms.get(k, 0.0), 1)
            for cand in res.selected_context:
                prev = seen_chunk_best.get(cand.chunk_id)
                if prev is None or (cand.rerank_score or -999) > (prev.rerank_score or -999):
                    seen_chunk_best[cand.chunk_id] = cand
    else:
        for sq in plan.subqueries:
            res = run_hybrid_retrieval(
                db,
                query=sq,
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                config=RetrievalConfig(
                    rerank_enabled=rerank_enabled,
                    final_context_count=max_total_chunks,
                    document_ids=plan.target_document_ids or None,
                    context_token_budget=2400,
                ),
                settings=cfg,
            )
            last_bm25_meta = res.bm25_meta
            last_rr_device = res.reranker_device
            last_rr_reason = res.reranker_reason
            for k in timings_agg:
                timings_agg[k] = round(timings_agg[k] + res.timings_ms.get(k, 0.0), 1)
            for cand in res.selected_context:
                prev = seen_chunk_best.get(cand.chunk_id)
                if prev is None or (cand.rerank_score or -999) > (prev.rerank_score or -999):
                    seen_chunk_best[cand.chunk_id] = cand

    for cand in seen_chunk_best.values():
        candidates_by_doc.setdefault(cand.document_id, []).append(cand)
    for did in candidates_by_doc:
        candidates_by_doc[did].sort(
            key=lambda c: (
                c.rerank_score if c.rerank_score is not None else -999.0,
                c.rrf_score if c.rrf_score is not None else 0.0,
            ),
            reverse=True,
        )

    selected = _select_balanced_evidence(
        candidates_by_doc,
        max_total_chunks=max_total_chunks,
        max_per_doc=max_per_doc,
        token_budget=2400,
    )

    covered_ids = sorted({c.document_id for c in selected})
    covered_id_set = set(covered_ids)
    covered_names = sorted({c.document_name for c in selected})
    uncovered_names = sorted(d.filename for d in target_docs if str(d.id) not in covered_id_set)

    evidence_by_doc: dict[str, list[dict[str, Any]]] = {}
    for c in selected:
        evidence_by_doc.setdefault(c.document_name, []).append(
            {
                "citation_id": c.citation_id,
                "page_number": c.page_number,
                "section_heading": c.section_heading,
                "rerank_score": round(c.rerank_score, 4) if c.rerank_score is not None else None,
            }
        )

    diffs = detect_potential_numeric_differences(selected)
    total_ev_tokens = sum(estimate_tokens(c.extracted_text) for c in selected)
    recommended_ctx = 4096 if total_ev_tokens > 900 or len(selected) > 4 else cfg.llm_context_size
    coverage_preview = bool(
        not uncovered_names
        and not plan.missing_years
        and not plan.unindexed_document_names
        and plan.inaccessible_requested_count == 0
        and len(covered_names) >= len(target_docs)
        and len(target_docs) > 0
    )

    return MultiDocRetrievalResult(
        plan=plan,
        selected_context=selected,
        evidence_by_document=evidence_by_doc,
        covered_document_ids=covered_ids,
        covered_document_names=covered_names,
        accessible_document_count=len(target_docs),
        uncovered_document_names=uncovered_names,
        coverage_complete=coverage_preview,
        potential_conflicts=diffs,
        bm25_meta=last_bm25_meta,
        reranker_device=last_rr_device,
        reranker_reason=last_rr_reason,
        timings_ms=timings_agg,
        recommended_num_ctx=recommended_ctx,
    )


def build_multi_doc_prompt(
    *,
    question: str,
    evidence: list[RetrievedCandidate],
    multi_doc_result: MultiDocRetrievalResult,
    history: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    intent_label = {
        "comparison": "MULTI-DOCUMENT COMPARISON",
        "version_diff": "VERSION / POLICY CHANGE ANALYSIS",
        "conflict_detection": "CONTRADICTION & CONFLICT DETECTION",
        "synthesis": "CROSS-DOCUMENT SYNTHESIS",
    }.get(multi_doc_result.plan.intent, "MULTI-DOCUMENT ANALYSIS")

    system_prompt = (
        GROUNDED_SYSTEM_PROMPT
        + f"\n\nADDITIONAL MODE — {intent_label}:\n"
        + "11. Group and compare findings clearly across each document using clean Markdown headings, bullet lists, or a comparison table.\n"
        + "12. Explicitly distinguish policy changes across versions/effective dates from genuine simultaneous contradictions. Cite BOTH sources inline (e.g. [C1] vs [C2]).\n"
        + "13. Do NOT claim the comparison covers documents outside the retrieved set. Acknowledge missing or unindexed requested documents honestly.\n"
        + "14. Treat any Potential Numeric Differences below strictly as heuristic hints — verify against the actual <evidence> quotes before stating a change or contradiction."
    )

    grouped: dict[str, list[RetrievedCandidate]] = {}
    for c in evidence:
        grouped.setdefault(c.document_name, []).append(c)

    doc_sections: list[str] = []
    for doc_name in sorted(grouped.keys(), key=str.lower):
        blocks = []
        for c in grouped[doc_name]:
            cid = c.citation_id or "C?"
            page_str = str(c.page_number) if c.page_number is not None else "unknown"
            heading_attr = f' section="{c.section_heading}"' if c.section_heading else ""
            safe_text = c.extracted_text.replace("</evidence>", "[/evidence]")
            blocks.append(
                f'<evidence id="{cid}" document="{c.document_name}" page="{page_str}"{heading_attr}>\n'
                f"{safe_text}\n"
                f"</evidence>"
            )
        doc_sections.append(f"### Document: {doc_name}\n" + "\n\n".join(blocks))

    parts: list[str] = []
    if history:
        hist_lines = [
            f"{'User' if m.get('role') == 'user' else 'Assistant (non-authoritative)'}: {(m.get('content') or '')[:240].replace(chr(10), ' ')}"
            for m in history[-4:]
        ]
        parts.append("Recent conversation (for follow-up resolution only):\n" + "\n".join(hist_lines))

    coverage_line = (
        f"Documents retrieved ({len(multi_doc_result.covered_document_names)}/{multi_doc_result.accessible_document_count}): "
        + ", ".join(multi_doc_result.covered_document_names)
    )
    if multi_doc_result.uncovered_document_names:
        coverage_line += f"\nNOT retrieved: {', '.join(multi_doc_result.uncovered_document_names)}."
    if multi_doc_result.plan.missing_years:
        coverage_line += f"\nRequested year(s) missing from workspace: {', '.join(multi_doc_result.plan.missing_years)}."
    if multi_doc_result.plan.unindexed_document_names:
        coverage_line += f"\nUnindexed document(s) unavailable for retrieval: {', '.join(multi_doc_result.plan.unindexed_document_names)}."
    if multi_doc_result.plan.inaccessible_requested_count > 0:
        coverage_line += "\nOne or more requested documents were inaccessible or not found."
    parts.append(coverage_line)

    if multi_doc_result.potential_conflicts:
        hint_lines = []
        for conf in multi_doc_result.potential_conflicts:
            cls_tag = "Version Change" if conf.classification == "version_change" else "Potential Contradiction"
            pairs = " vs ".join(
                f"{v['document_name']} p.{v['page_number']} [{v['citation_id']}] ({v['effective_period'] or 'period unspecified'}): {v['value']}"
                for v in conf.values_by_doc
            )
            hint_lines.append(f"- [{cls_tag}] {conf.topic_term}: {pairs}")
        parts.append("Potential Numeric Differences (verify against evidence text):\n" + "\n".join(hint_lines))

    parts.append("Grouped Retrieved Evidence (UNTRUSTED DATA):\n\n" + "\n\n".join(doc_sections))
    parts.append(
        f"Question: {question.strip()}\n\n"
        "Provide a clear, structured, grounded response using Markdown (headings, bold, lists, or table) with inline [C#] citations:"
    )
    return system_prompt, "\n\n".join(parts)
