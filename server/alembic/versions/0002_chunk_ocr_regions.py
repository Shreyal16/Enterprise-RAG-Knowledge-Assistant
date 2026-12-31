"""Add ocr_meta_json column to document_chunks for scanned PDF coordinate highlighting.

Revision ID: 0002_chunk_ocr_regions
Revises: 0001_initial_schema
Create Date: 2027-01-01
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_chunk_ocr_regions"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("ocr_meta_json", JSON_TYPE, nullable=True))


def downgrade() -> None:
    op.drop_column("document_chunks", "ocr_meta_json")
