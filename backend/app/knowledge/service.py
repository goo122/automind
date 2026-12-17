"""Knowledge base, versioned document ingestion intake, jobs, chunks, and withdrawal service."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.access.service import VerifiedContext
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import (
    acquire_idempotency_slot,
    complete_idempotency_slot,
    compute_request_hash,
)
from app.core.schemas import Page
from app.knowledge.base import DEFAULT_EMBEDDING_SPACE_ID
from app.knowledge.lifecycle_ops import KnowledgeLifecycleMixin
from app.knowledge.mappers import _decode_cursor, _encode_cursor, _row_to_kb
from app.knowledge.schemas import CreateKnowledgeBaseRequest, KnowledgeBaseDetail
from app.knowledge.upload_ops import KnowledgeUploadMixin

__all__ = ["DEFAULT_EMBEDDING_SPACE_ID", "KnowledgeService"]


class KnowledgeService(KnowledgeUploadMixin, KnowledgeLifecycleMixin):
    """Orchestrates KB lifecycle, versioned document uploads, job retries, and withdrawal."""

    async def create_kb(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        idempotency_key: str,
        body: CreateKnowledgeBaseRequest,
        request_id: str,
    ) -> tuple[KnowledgeBaseDetail, bool]:
        """Create a project-scoped knowledge base and active index generation atomically."""
        clean_name = body.name.strip()
        if not clean_name:
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message="Knowledge base name must not be blank",
            )
        clean_desc = body.description.strip()
        req_hash = compute_request_hash({"name": clean_name, "description": clean_desc})

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            idem_id, hit = await acquire_idempotency_slot(
                uow.session,
                scope_level="project",
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                operation="kb.create",
                resource_key=f"project:{project_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                row = await self._fetch_kb_row(uow.session, hit.resource_ref_id)
                return _row_to_kb(row), True

            kb_id = uuid4()
            gen_id = uuid4()
            space_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT mp.embedding_space_id
                        FROM public.project_ai_settings AS pai
                        JOIN public.model_profiles AS mp ON mp.id = pai.embedding_profile_id
                        WHERE pai.tenant_id = :tenant_id
                          AND pai.project_id = :project_id
                          AND mp.enabled = true
                          AND mp.embedding_space_id IS NOT NULL
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id},
                )
            ).mappings().first()
            resolved_space_id = (
                UUID(str(space_row["embedding_space_id"]))
                if space_row is not None
                else self._default_embedding_space_id
            )
            try:
                async with uow.session.begin_nested():
                    await uow.session.execute(
                        text(
                            """
                            INSERT INTO public.knowledge_bases (
                                id, tenant_id, project_id, name, description,
                                status, active_generation_id, revision, created_by
                            ) VALUES (
                                :id, :tenant_id, :project_id, :name, :description,
                                'active', :active_generation_id, 1, :created_by
                            )
                            """
                        ),
                        {
                            "id": kb_id,
                            "tenant_id": tenant_id,
                            "project_id": project_id,
                            "name": clean_name,
                            "description": clean_desc,
                            "active_generation_id": gen_id,
                            "created_by": ctx.user_id,
                        },
                    )
                    await uow.session.execute(
                        text(
                            """
                            INSERT INTO public.index_generations (
                                id, tenant_id, project_id, kb_id, generation_no,
                                embedding_space_id, chunking_profile, status, activated_at
                            ) VALUES (
                                :id, :tenant_id, :project_id, :kb_id, 1,
                                :embedding_space_id, 'automotive_v1', 'active', now()
                            )
                            """
                        ),
                        {
                            "id": gen_id,
                            "tenant_id": tenant_id,
                            "project_id": project_id,
                            "kb_id": kb_id,
                            "embedding_space_id": resolved_space_id,
                        },
                    )
            except IntegrityError as exc:
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message=f"Knowledge base '{clean_name}' already exists in this project",
                ) from exc

            assert idem_id is not None
            await complete_idempotency_slot(
                uow.session,
                record_id=idem_id,
                status_code=201,
                resource_ref_type="knowledge_base",
                resource_ref_id=kb_id,
            )
            await self._append_audit(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                action="knowledge_base.created",
                resource_type="knowledge_base",
                resource_id=kb_id,
                request_id=request_id,
                metadata={"name": clean_name, "generation_id": str(gen_id)},
            )
            row = await self._fetch_kb_row(uow.session, kb_id)
            return _row_to_kb(row), False

    async def list_kbs(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> Page[KnowledgeBaseDetail]:
        """List project-scoped knowledge bases with cursor pagination."""
        params: dict[str, Any] = {"limit_plus_one": page_size + 1}
        where_extra = ""
        if cursor is not None:
            cursor_ts, cursor_id = _decode_cursor(cursor)
            where_extra = "AND (created_at, id) < (:cursor_ts, :cursor_id)"
            params["cursor_ts"] = cursor_ts
            params["cursor_id"] = cursor_id

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    text(
                        f"""
                        SELECT id, tenant_id, project_id, name, description, status,
                               active_generation_id, revision, created_at, updated_at
                        FROM public.knowledge_bases
                        WHERE status = 'active'
                          {where_extra}
                        ORDER BY created_at DESC, id DESC
                        LIMIT :limit_plus_one
                        """
                    ),
                    params,
                )
            ).mappings().all()

        has_more = len(rows) > page_size
        items = [_row_to_kb(r) for r in rows[:page_size]]
        next_cursor = (
            _encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
        )
        return Page(items=items, next_cursor=next_cursor)

    async def get_kb(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
    ) -> KnowledgeBaseDetail:
        """Fetch knowledge base details within tenant/project RLS scope."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = await self._fetch_kb_row(uow.session, kb_id)
            return _row_to_kb(row)
