"""Shared base state, audit helper, and KB lookup for KnowledgeService mixins."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError
from app.core.storage import ObjectStorage

DEFAULT_EMBEDDING_SPACE_ID = UUID("01930000-0000-7000-8000-000000000901")


class KnowledgeServiceBase:
    """Shared infrastructure dependencies and RLS-scoped helpers for knowledge operations."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStorage,
        default_embedding_space_id: UUID = DEFAULT_EMBEDDING_SPACE_ID,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._default_embedding_space_id = default_embedding_space_id

    async def _append_audit(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        project_id: UUID,
        actor_id: UUID,
        action: str,
        resource_type: str,
        resource_id: UUID,
        request_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await session.execute(
            text(
                """
                INSERT INTO public.audit_events (
                    tenant_id, project_id, actor_id, action,
                    resource_type, resource_id, result, request_id, metadata_json
                ) VALUES (
                    :tenant_id, :project_id, :actor_id, :action,
                    :resource_type, :resource_id, 'succeeded', :request_id,
                    CAST(:metadata_json AS jsonb)
                )
                """
            ),
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "actor_id": actor_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "request_id": request_id,
                "metadata_json": json.dumps(metadata or {}, ensure_ascii=False),
            },
        )

    async def _fetch_kb_row(self, session: AsyncSession, kb_id: UUID) -> Any:
        row = (
            await session.execute(
                text(
                    """
                    SELECT id, tenant_id, project_id, name, description, status,
                           active_generation_id, revision, created_at, updated_at
                    FROM public.knowledge_bases
                    WHERE id = :kb_id
                    """
                ),
                {"kb_id": kb_id},
            )
        ).mappings().first()
        if row is None:
            raise AppError(
                status_code=404,
                code="KB_NOT_FOUND",
                message="Knowledge base not found",
            )
        return row
