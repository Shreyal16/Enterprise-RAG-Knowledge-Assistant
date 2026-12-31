from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.document import DocumentChunk
from app.models.workspace import WorkspaceIndexState


def bump_workspace_index_generation(db: Session, workspace_id: uuid.UUID) -> int:
    """Atomically increment persistent index_generation inside the CURRENT DB transaction.

    Must be called after flushing chunk inserts/updates/deletes and BEFORE db.commit().
    If the surrounding transaction rolls back, index_generation rolls back with it.
    """
    now = datetime.now(timezone.utc)
    chunk_count = int(
        db.execute(
            select(func.count(DocumentChunk.chunk_id)).where(
                DocumentChunk.workspace_id == workspace_id
            )
        ).scalar_one()
    )

    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        stmt = (
            pg_insert(WorkspaceIndexState)
            .values(
                workspace_id=workspace_id,
                index_generation=1,
                chunk_count=chunk_count,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[WorkspaceIndexState.workspace_id],
                set_={
                    "index_generation": WorkspaceIndexState.index_generation + 1,
                    "chunk_count": chunk_count,
                    "updated_at": now,
                },
            )
            .returning(WorkspaceIndexState.index_generation)
        )
        return int(db.execute(stmt).scalar_one())

    # Portable fallback for SQLite unit tests
    state = db.get(WorkspaceIndexState, workspace_id)
    if state is None:
        state = WorkspaceIndexState(
            workspace_id=workspace_id,
            index_generation=1,
            chunk_count=chunk_count,
            updated_at=now,
        )
        db.add(state)
    else:
        state.index_generation += 1
        state.chunk_count = chunk_count
        state.updated_at = now
    db.flush()
    return int(state.index_generation)


def get_workspace_index_generation(db: Session, workspace_id: uuid.UUID) -> int:
    state = db.get(WorkspaceIndexState, workspace_id)
    return int(state.index_generation) if state is not None else 0
