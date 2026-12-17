"""Immutable authorization scope passed across application services."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class ProjectScope:
    """Server-constructed tenant/project authorization context."""

    tenant_id: UUID
    project_id: UUID
    user_id: UUID
    permissions: frozenset[str]
