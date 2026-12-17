"""Document, version, job, and chunk query operations for KnowledgeService."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.schemas import Page
from app.knowledge.base import KnowledgeServiceBase
from app.knowledge.mappers import (
    _decode_cursor,
    _encode_cursor,
    _row_to_doc_base,
    _row_to_job,
    _row_to_version,
)
from app.knowledge.schemas import (
    ChunkDetail,
    DocumentDetail,
    DocumentVersionSummary,
    JobSummary,
)


class KnowledgeQueryMixin(KnowledgeServiceBase):
    """Read-only document hydration, pagination, job status, and chunk inspection."""

    async def _fetch_version_map(
        self, session: AsyncSession, version_ids: list[UUID]
    ) -> dict[UUID, DocumentVersionSummary]:
        if not version_ids:
            return {}
        rows = (
            await session.execute(
                text(
                    """
                    SELECT id, version_no, filename, mime_type, size_bytes, checksum_sha256,
                           display_name, category, tags, effective_from, effective_to,
                           status, scan_status, published_at, superseded_at,
                           history_expires_at, created_at
                    FROM public.document_versions
                    WHERE id = ANY(CAST(:ids AS uuid[]))
                    """
                ),
                {"ids": version_ids},
            )
        ).mappings().all()
        return {UUID(str(r["id"])): _row_to_version(r) for r in rows}

    async def _fetch_latest_jobs_for_versions(
        self, session: AsyncSession, version_ids: list[UUID]
    ) -> dict[UUID, JobSummary]:
        if not version_ids:
            return {}
        rows = (
            await session.execute(
                text(
                    """
                    SELECT DISTINCT ON (version_id)
                           id, tenant_id, project_id, kb_id, document_id, version_id,
                           generation_id, build_id, job_type, status, attempt, max_attempts,
                           lease_epoch, error_code, error_message,
                           created_at, updated_at, finished_at
                    FROM public.document_processing_jobs
                    WHERE version_id = ANY(CAST(:ids AS uuid[]))
                    ORDER BY version_id, created_at DESC, id DESC
                    """
                ),
                {"ids": version_ids},
            )
        ).mappings().all()
        return {UUID(str(r["version_id"])): _row_to_job(r) for r in rows}

    async def _hydrate_documents(
        self, session: AsyncSession, doc_rows: list[Any]
    ) -> list[DocumentDetail]:
        version_ids: list[UUID] = []
        latest_version_ids: list[UUID] = []
        for r in doc_rows:
            if r["published_version_id"] is not None:
                version_ids.append(UUID(str(r["published_version_id"])))
            if r["desired_version_id"] is not None:
                des_ver_id = UUID(str(r["desired_version_id"]))
                version_ids.append(des_ver_id)
                latest_version_ids.append(des_ver_id)
        unique_ver_ids = list(dict.fromkeys(version_ids))
        versions = await self._fetch_version_map(session, unique_ver_ids)
        jobs = await self._fetch_latest_jobs_for_versions(
            session, list(dict.fromkeys(latest_version_ids))
        )
        items: list[DocumentDetail] = []
        for r in doc_rows:
            pub_id = UUID(str(r["published_version_id"])) if r["published_version_id"] else None
            des_id = UUID(str(r["desired_version_id"])) if r["desired_version_id"] else None
            items.append(
                _row_to_doc_base(
                    r,
                    published_version=versions.get(pub_id) if pub_id else None,
                    desired_version=versions.get(des_id) if des_id else None,
                    latest_job=jobs.get(des_id) if des_id else None,
                )
            )
        return items

    async def list_documents(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        category: str | None = None,
        tag: str | None = None,
        status_filter: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> Page[DocumentDetail]:
        """List documents in a knowledge base with snapshot metadata filters."""
        clauses = ["d.kb_id = :kb_id"]
        params: dict[str, Any] = {"kb_id": kb_id, "limit_plus_one": page_size + 1}

        if status_filter is not None:
            clauses.append("d.status = :status_filter")
            params["status_filter"] = status_filter
        if category is not None:
            clauses.append("COALESCE(pub.category, des.category) = :category")
            params["category"] = category
        if tag is not None:
            clauses.append(":tag = ANY(COALESCE(pub.tags, des.tags))")
            params["tag"] = tag
        if cursor is not None:
            cursor_ts, cursor_id = _decode_cursor(cursor)
            clauses.append("(d.created_at, d.id) < (:cursor_ts, :cursor_id)")
            params["cursor_ts"] = cursor_ts
            params["cursor_id"] = cursor_id

        where_sql = " AND ".join(clauses)
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            await self._fetch_kb_row(uow.session, kb_id)
            rows = list(
                (
                    await uow.session.execute(
                        text(
                            f"""
                            SELECT d.id, d.tenant_id, d.project_id, d.kb_id, d.title, d.status,
                                   d.revision, d.latest_version_no, d.published_version_id,
                                   d.desired_version_id, d.withdrawn_at, d.created_at, d.updated_at
                            FROM public.documents AS d
                            LEFT JOIN public.document_versions AS pub
                              ON pub.id = d.published_version_id
                            LEFT JOIN public.document_versions AS des
                              ON des.id = d.desired_version_id
                            WHERE {where_sql}
                            ORDER BY d.created_at DESC, d.id DESC
                            LIMIT :limit_plus_one
                            """
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
            has_more = len(rows) > page_size
            items = await self._hydrate_documents(uow.session, rows[:page_size])

        next_cursor = (
            _encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
        )
        return Page(items=items, next_cursor=next_cursor)

    async def get_document(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        document_id: UUID,
    ) -> DocumentDetail:
        """Fetch a single logical document with published, desired, and job status."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, tenant_id, project_id, kb_id, title, status,
                               revision, latest_version_no, published_version_id,
                               desired_version_id, withdrawn_at, created_at, updated_at
                        FROM public.documents
                        WHERE id = :document_id
                        """
                    ),
                    {"document_id": document_id},
                )
            ).mappings().first()
            if row is None:
                raise AppError(
                    status_code=404,
                    code="DOCUMENT_NOT_FOUND",
                    message="Document not found",
                )
            return (await self._hydrate_documents(uow.session, [row]))[0]

    async def list_document_versions(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        document_id: UUID,
    ) -> Page[DocumentVersionSummary]:
        """List immutable versions for a document in descending version order."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            exists = (
                await uow.session.execute(
                    text("SELECT 1 FROM public.documents WHERE id = :document_id"),
                    {"document_id": document_id},
                )
            ).scalar()
            if exists is None:
                raise AppError(
                    status_code=404,
                    code="DOCUMENT_NOT_FOUND",
                    message="Document not found",
                )
            rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, version_no, filename, mime_type, size_bytes, checksum_sha256,
                               display_name, category, tags, effective_from, effective_to,
                               status, scan_status, published_at, superseded_at,
                               history_expires_at, created_at
                        FROM public.document_versions
                        WHERE document_id = :document_id
                        ORDER BY version_no DESC
                        """
                    ),
                    {"document_id": document_id},
                )
            ).mappings().all()
        return Page(items=[_row_to_version(r) for r in rows], next_cursor=None)

    async def get_job(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        job_id: UUID,
    ) -> JobSummary:
        """Fetch asynchronous ingestion job status within tenant/project RLS scope."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, tenant_id, project_id, kb_id, document_id, version_id,
                               generation_id, build_id, job_type, status, attempt, max_attempts,
                               lease_epoch, error_code, error_message,
                               created_at, updated_at, finished_at
                        FROM public.document_processing_jobs
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job_id},
                )
            ).mappings().first()
            if row is None:
                raise AppError(
                    status_code=404,
                    code="JOB_NOT_FOUND",
                    message="Processing job not found",
                )
            return _row_to_job(row)

    async def get_chunk(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        document_id: UUID,
        version_id: UUID,
        chunk_id: UUID,
    ) -> ChunkDetail:
        """Inspect a chunk belonging to a published or non-expired 30-day superseded version."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT c.id, c.document_id, c.version_id, c.generation_id, c.build_id,
                               c.chunk_index, c.page_start, c.page_end, c.section_path,
                               c.content, c.token_count, c.created_at,
                               d.status AS document_status,
                               dv.status AS version_status,
                               dv.display_name, dv.category, dv.tags,
                               dv.effective_from, dv.effective_to
                        FROM public.document_chunks AS c
                        JOIN public.documents AS d ON d.id = c.document_id
                        JOIN public.document_versions AS dv ON dv.id = c.version_id
                        WHERE c.id = :chunk_id
                          AND c.document_id = :document_id
                          AND c.version_id = :version_id
                          AND d.status = 'active'
                          AND (
                              dv.status = 'published'
                              OR (
                                  dv.status = 'superseded'
                                  AND (
                                      dv.history_expires_at IS NULL
                                      OR dv.history_expires_at > now()
                                  )
                              )
                          )
                        """
                    ),
                    {
                        "chunk_id": chunk_id,
                        "document_id": document_id,
                        "version_id": version_id,
                    },
                )
            ).mappings().first()
            if row is None:
                raise AppError(
                    status_code=404,
                    code="CHUNK_NOT_FOUND",
                    message="Chunk not found or unavailable",
                )
            return ChunkDetail(
                id=UUID(str(row["id"])),
                document_id=UUID(str(row["document_id"])),
                version_id=UUID(str(row["version_id"])),
                generation_id=UUID(str(row["generation_id"])),
                build_id=UUID(str(row["build_id"])),
                chunk_index=int(row["chunk_index"]),
                page_start=int(row["page_start"]) if row["page_start"] is not None else None,
                page_end=int(row["page_end"]) if row["page_end"] is not None else None,
                section_path=str(row["section_path"]),
                content=str(row["content"]),
                token_count=int(row["token_count"]),
                document_status=str(row["document_status"]),
                version_status=str(row["version_status"]),
                display_name=str(row["display_name"]),
                category=str(row["category"]),
                tags=list(row["tags"] or []),
                effective_from=row["effective_from"],
                effective_to=row["effective_to"],
                created_at=row["created_at"],
            )
