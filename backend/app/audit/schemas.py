"""Pydantic schemas for dual-branch audit queries."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class AuditEventItem(BaseModel):
    """Sanitized audit event item returned by tenant and project audit endpoints."""

    id: UUID
    tenant_id: UUID | None
    project_id: UUID | None
    actor_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID | None
    result: str
    request_id: str
    metadata: dict[str, Any]
    created_at: datetime
