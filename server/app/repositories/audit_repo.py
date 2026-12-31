from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.evaluation import AuditEvent


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    user_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    ev = AuditEvent(
        event_type=event_type,
        user_id=user_id,
        workspace_id=workspace_id,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_json=metadata,
    )
    db.add(ev)
    db.flush()
    return ev
