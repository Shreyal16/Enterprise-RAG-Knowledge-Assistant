from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import build_storage_key, compute_sha256, get_storage_backend
from app.ingestion.pipeline import run_ingestion_pipeline
from app.models.document import Document
from app.models.evaluation import EvaluationDataset
from app.repositories.document_repo import create_document_record

SAMPLE_CORPUS_DOCS: list[dict[str, str]] = [
    {
        "filename": "eval_handbook_2024.md",
        "content": (
            "# Employee Leave Policy 2024\n\n"
            "Effective 2024-01-01. Full-time employees receive 15 days of annual vacation leave. "
            "Parental leave is 8 weeks fully paid. Carryover limit is 5 days per year."
        ),
    },
    {
        "filename": "eval_handbook_2025.md",
        "content": (
            "# Employee Leave Policy 2025\n\n"
            "Effective 2025-01-01. Full-time employees receive 20 days of annual vacation leave. "
            "Parental leave increased to 12 weeks fully paid. Carryover limit is 7 days per year."
        ),
    },
    {
        "filename": "eval_handbook_2026.md",
        "content": (
            "# Employee Leave Policy 2026\n\n"
            "Effective 2026-01-01. Full-time employees receive 22 days of annual vacation leave. "
            "Parental leave expanded to 16 weeks fully paid. Carryover limit is 10 days per year."
        ),
    },
    {
        "filename": "eval_travel_rates.md",
        "content": (
            "# Travel Expense Reimbursement Rates 2026\n\n"
            "| Expense Category | Daily Cap | Receipt Required |\n"
            "| --- | --- | --- |\n"
            "| Domestic Meals | $75 | Over $25 |\n"
            "| Hotel Lodging | $220 | Always |\n"
            "| Ground Transit | $60 | Over $20 |\n"
        ),
    },
    {
        "filename": "eval_runbook_ops.md",
        "content": (
            "# Production Database Migration Runbook\n\n"
            "Mandatory rollback procedure identifier XKCD-9042-BETA applies to all production schema migrations. "
            "On-call engineers must verify snapshot checksums before promoting replicas."
        ),
    },
    {
        "filename": "eval_api_spec_a_2026.md",
        "content": (
            "# API Gateway Specification A\n\n"
            "Effective 2026-01-01. Default API request timeout is 30 seconds for all public REST endpoints."
        ),
    },
    {
        "filename": "eval_api_spec_b_2026.md",
        "content": (
            "# API Gateway Specification B\n\n"
            "Effective 2026-01-01. Default API request timeout is 60 seconds for all public REST endpoints."
        ),
    },
]

SAMPLE_EVAL_ITEMS: list[dict[str, Any]] = [
    {
        "category": "simple_factual",
        "question": "How many weeks of paid parental leave are offered in 2026?",
        "expected_documents": ["eval_handbook_2026.md"],
        "expected_facts": ["16"],
        "reference_answer": "Full-time employees receive 16 weeks of fully paid parental leave in 2026.",
        "expected_unanswerable": False,
    },
    {
        "category": "multi_document",
        "question": "Compare the annual vacation leave in the 2024, 2025 and 2026 handbooks.",
        "expected_documents": ["eval_handbook_2024.md", "eval_handbook_2025.md", "eval_handbook_2026.md"],
        "expected_facts": ["15", "20", "22"],
        "reference_answer": "Annual vacation leave increased from 15 days (2024) to 20 days (2025) and 22 days (2026).",
        "expected_unanswerable": False,
    },
    {
        "category": "exact_keyword",
        "question": "What rollback procedure identifier applies to production schema migrations?",
        "expected_documents": ["eval_runbook_ops.md"],
        "expected_facts": ["xkcd-9042-beta"],
        "reference_answer": "The mandatory rollback procedure identifier is XKCD-9042-BETA.",
        "expected_unanswerable": False,
    },
    {
        "category": "table_based",
        "question": "What is the daily cap for hotel lodging in the travel reimbursement table?",
        "expected_documents": ["eval_travel_rates.md"],
        "expected_facts": ["220"],
        "reference_answer": "The daily cap for hotel lodging is $220 and a receipt is always required.",
        "expected_unanswerable": False,
    },
    {
        "category": "conflicting_docs",
        "question": "Identify contradictions in the default API request timeout across the 2026 API specifications.",
        "expected_documents": ["eval_api_spec_a_2026.md", "eval_api_spec_b_2026.md"],
        "expected_facts": ["30", "60"],
        "reference_answer": "API Gateway Specification A specifies 30 seconds while Specification B specifies 60 seconds, both effective 2026-01-01.",
        "expected_unanswerable": False,
    },
    {
        "category": "version_diff",
        "question": "What changed in the carryover limit between the 2024 and 2026 handbooks?",
        "expected_documents": ["eval_handbook_2024.md", "eval_handbook_2026.md"],
        "expected_facts": ["5", "10"],
        "reference_answer": "The carryover limit increased from 5 days in 2024 to 10 days in 2026.",
        "expected_unanswerable": False,
    },
    {
        "category": "unanswerable",
        "question": "What is the secret launch code for Project Mars Colony?",
        "expected_documents": [],
        "expected_facts": [],
        "reference_answer": None,
        "expected_unanswerable": True,
    },
]

DEFAULT_DATASET_NAME = "Enterprise RAG Benchmark (7 Categories)"


def seed_sample_corpus_and_dataset(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> dict[str, Any]:
    """Idempotently upload & index the 7-category synthetic enterprise corpus and dataset."""
    storage = get_storage_backend()
    seeded_docs: list[str] = []
    reused_docs: list[str] = []

    for spec in SAMPLE_CORPUS_DOCS:
        data = spec["content"].encode("utf-8")
        sha = compute_sha256(data)
        existing = db.scalar(
            select(Document).where(
                Document.workspace_id == workspace_id,
                Document.sha256 == sha,
            )
        )
        if existing is not None:
            if existing.status != "INDEXED":
                run_ingestion_pipeline(existing.id)
            reused_docs.append(existing.filename)
            continue

        doc_id = uuid.uuid4()
        key = build_storage_key(str(workspace_id), str(doc_id), 1, ".md")
        storage.save_bytes(key, data, content_type="text/markdown")
        create_document_record(
            db,
            doc_id=doc_id,
            workspace_id=workspace_id,
            owner_id=owner_id,
            filename=spec["filename"],
            storage_key=key,
            mime_type="text/markdown",
            file_size=len(data),
            sha256=sha,
            visibility="workspace",
        )
        db.commit()
        res = run_ingestion_pipeline(doc_id)
        if res.get("status") != "INDEXED":
            raise RuntimeError(f"Failed to index sample document {spec['filename']}")
        seeded_docs.append(spec["filename"])

    ds = db.scalar(
        select(EvaluationDataset).where(
            EvaluationDataset.workspace_id == workspace_id,
            EvaluationDataset.name == DEFAULT_DATASET_NAME,
        )
    )
    if ds is None:
        ds = EvaluationDataset(
            workspace_id=workspace_id,
            name=DEFAULT_DATASET_NAME,
            description=(
                "Synthetic 7-category enterprise RAG evaluation dataset covering factual QA, "
                "multi-doc comparison, exact keyword, table lookup, contradictory specs, "
                "version diff, and unanswerable abstention."
            ),
            items_json=SAMPLE_EVAL_ITEMS,
            created_by=owner_id,
        )
        db.add(ds)
        db.commit()
        db.refresh(ds)

    return {
        "dataset": {
            "id": str(ds.id),
            "name": ds.name,
            "description": ds.description,
            "item_count": len(ds.items_json or []),
        },
        "seeded_documents": seeded_docs,
        "reused_documents": reused_docs,
    }
