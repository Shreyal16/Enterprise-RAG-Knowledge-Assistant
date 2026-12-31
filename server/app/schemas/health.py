from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ComponentHealth(BaseModel):
    service: str
    status: str  # ok | degraded | unavailable
    detail: str | None = None
    metadata: dict[str, Any] | None = None


class HealthSummaryResponse(BaseModel):
    status: str  # ok | degraded
    app_name: str
    app_env: str
    components: list[ComponentHealth]
    storage_all_on_required_drive: bool
    storage_warning_count: int
