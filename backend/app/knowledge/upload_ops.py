"""Document upload and immutable versioning operations for KnowledgeService."""

from __future__ import annotations

import io
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext, parse_if_match_revision
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import (
    acquire_idempotency_slot,
    complete_idempotency_slot,
    compute_request_hash,
)
from app.core.storage import StoredObject
from app.knowledge.mappers import _row_to_job, _row_to_version
from app.knowledge.query_ops import KnowledgeQueryMixin
from app.knowledge.schemas import DocumentUploadResult
from app.knowledge.validation import (
    normalize_tags,
    validate_effective_range,
    validate_upload_payload,
)


class KnowledgeUploadMixin(KnowledgeQueryMixin):
    """Idempotent document upload and new-version creation with S3 cleanup safety."""

    async def _check_existing_idempotency(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        project_id: UUID,
        actor_id: UUID,
        operation: str,
        resource_key: str,
        idempotency_key: str,
        request_hash: str,
    ) -> UUID | None:
        row = (
            await session.execute(
                text(
                    """
                    SELECT request_hash, state, resource_ref_id
                    FROM public.idempotency_records
                    WHERE scope_level = 'project'
                      AND tenant_id = :tenant_id
                      AND project_id = :project_id
                      AND actor_id = :actor_id
                      AND operation = :operation
                      AND resource_key = :resource_key
                      AND idempotency_key = :idempotency_key
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor_id": actor_id,
                    "operation": operation,
                    "resource_key": resource_key,
                    "idempotency_key": idempotency_key,
                },
            )
        ).mappings().first()
        if row is None:
            return None
        if str(row["request_hash"]) != request_hash:
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_CONFLICT",
                message="Idempotency-Key was reused with a different request payload",
            )
        if str(row["state"]) == "processing":
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_IN_PROGRESS",
                message="A request with this Idempotency-Key is currently processing",
            )
        return UUID(str(row["resource_ref_id"]))

    async def _load_upload_result_by_version(
        self, session: AsyncSession, version_id: UUID
    ) -> DocumentUploadResult:
        ver_row = (
            await session.execute(
                text(
                    """
                    SELECT id, document_id, version_no, filename, mime_type, size_bytes,
                           checksum_sha256, display_name, category, tags,
                           effective_from, effective_to, status, scan_status,
                           published_at, superseded_at, history_expires_at, created_at
                    FROM public.document_versions
                    WHERE id = :version_id
                    """
                ),
                {"version_id": version_id},
            )
        ).mappings().first()
        if ver_row is None:
            raise AppError(
                status_code=404,
                code="DOCUMENT_NOT_FOUND",
                message="Document version missing",
            )
        doc_row = (
            await session.execute(
                text(
                    """
                    SELECT id, tenant_id, project_id, kb_id, title, status, revision,
                           latest_version_no, published_version_id, desired_version_id,
                           withdrawn_at, created_at, updated_at
                    FROM public.documents
                    WHERE id = :doc_id
                    """
                ),
                {"doc_id": UUID(str(ver_row["document_id"]))},
            )
        ).mappings().first()
        job_row = (
            await session.execute(
                text(
                    """
                    SELECT id, tenant_id, project_id, kb_id, document_id, version_id,
                           generation_id, build_id, job_type, status, attempt, max_attempts,
                           lease_epoch, error_code, error_message,
                           created_at, updated_at, finished_at
                    FROM public.document_processing_jobs
                    WHERE version_id = :version_id
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """
                ),
                {"version_id": version_id},
            )
        ).mappings().first()
        assert doc_row is not None and job_row is not None
        hydrated_doc = (await self._hydrate_documents(session, [doc_row]))[0]
        return DocumentUploadResult(
            document=hydrated_doc,
            version=_row_to_version(ver_row),
            job=_row_to_job(job_row),
        )

    async def create_document_and_upload(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        idempotency_key: str,
        raw_filename: str | None,
        raw_bytes: bytes,
        title: str | None,
        display_name: str | None,
        category: str | None,
        tags: list[str] | str | None,
        effective_from: datetime | None,
        effective_to: datetime | None,
        request_id: str,
    ) -> tuple[DocumentUploadResult, bool]:
        """Create a new logical document, upload v1 to S3, and queue ingestion job."""
        validated = validate_upload_payload(raw_filename, raw_bytes)
        validate_effective_range(effective_from, effective_to)
        norm_tags = normalize_tags(tags)
        clean_title = (title or "").strip() or validated.safe_filename.rsplit(".", 1)[0]
        clean_display_name = (display_name or "").strip() or clean_title
        clean_category = (category or "").strip() or "general"
        if len(clean_title) > 255 or len(clean_display_name) > 255 or len(clean_category) > 64:
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message="Document metadata field exceeds allowed length",
            )

        req_hash = compute_request_hash(
            {
                "kb_id": str(kb_id),
                "title": clean_title,
                "filename": validated.safe_filename,
                "checksum": validated.checksum_sha256,
                "display_name": clean_display_name,
                "category": clean_category,
                "tags": norm_tags,
                "effective_from": effective_from.isoformat() if effective_from else None,
                "effective_to": effective_to.isoformat() if effective_to else None,
            }
        )

        # Preflight KB existence & completed idempotency replay before S3 upload
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            kb_row = await self._fetch_kb_row(uow.session, kb_id)
            if str(kb_row["status"]) != "active" or kb_row["active_generation_id"] is None:
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="Knowledge base has no active index generation",
                )
            replayed_ver_id = await self._check_existing_idempotency(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                operation="doc.create",
                resource_key=f"kb:{kb_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if replayed_ver_id is not None:
                return await self._load_upload_result_by_version(uow.session, replayed_ver_id), True

        doc_id = uuid4()
        version_id = uuid4()
        build_id = uuid4()
        job_id = uuid4()
        storage_key = (
            f"tenants/{tenant_id}/projects/{project_id}/documents/"
            f"{doc_id}/{validated.safe_filename}"
        )

        stored: StoredObject = await self._storage.put_object(
            storage_key,
            io.BytesIO(validated.raw_bytes),
            validated.size_bytes,
            validated.canonical_mime,
        )

        try:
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
                    operation="doc.create",
                    resource_key=f"kb:{kb_id}",
                    idempotency_key=idempotency_key,
                    request_hash=req_hash,
                )
                if hit is not None:
                    await self._storage.delete_object_version(
                        stored.storage_key, stored.storage_version_id
                    )
                    return await self._load_upload_result_by_version(
                        uow.session, hit.resource_ref_id
                    ), True

                kb_row = await self._fetch_kb_row(uow.session, kb_id)
                generation_id = UUID(str(kb_row["active_generation_id"]))

                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.documents (
                            id, tenant_id, project_id, kb_id, title, status,
                            desired_version_id, published_version_id,
                            latest_version_no, revision, created_by
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :title, 'active',
                            :desired_version_id, NULL,
                            1, 1, :created_by
                        )
                        """
                    ),
                    {
                        "id": doc_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "title": clean_title,
                        "desired_version_id": version_id,
                        "created_by": ctx.user_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_versions (
                            id, tenant_id, project_id, kb_id, document_id, version_no,
                            filename, mime_type, size_bytes, checksum_sha256,
                            storage_key, storage_version_id, display_name, category,
                            tags, effective_from, effective_to, status, scan_status, created_by
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id, 1,
                            :filename, :mime_type, :size_bytes, :checksum_sha256,
                            :storage_key, :storage_version_id, :display_name, :category,
                            CAST(:tags AS text[]), :effective_from, :effective_to,
                            'uploaded', 'pending', :created_by
                        )
                        """
                    ),
                    {
                        "id": version_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": doc_id,
                        "filename": validated.safe_filename,
                        "mime_type": validated.canonical_mime,
                        "size_bytes": stored.size_bytes,
                        "checksum_sha256": stored.checksum_sha256,
                        "storage_key": stored.storage_key,
                        "storage_version_id": stored.storage_version_id,
                        "display_name": clean_display_name,
                        "category": clean_category,
                        "tags": norm_tags,
                        "effective_from": effective_from,
                        "effective_to": effective_to,
                        "created_by": ctx.user_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_builds (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_no, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, 1, 'queued'
                        )
                        """
                    ),
                    {
                        "id": build_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": doc_id,
                        "version_id": version_id,
                        "generation_id": generation_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_processing_jobs (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_id, job_type, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, :build_id, 'ingest_version', 'queued'
                        )
                        """
                    ),
                    {
                        "id": job_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": doc_id,
                        "version_id": version_id,
                        "generation_id": generation_id,
                        "build_id": build_id,
                    },
                )
                assert idem_id is not None
                await complete_idempotency_slot(
                    uow.session,
                    record_id=idem_id,
                    status_code=202,
                    resource_ref_type="document_version",
                    resource_ref_id=version_id,
                )
                await self._append_audit(
                    uow.session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    actor_id=ctx.user_id,
                    action="document_version.uploaded",
                    resource_type="document_version",
                    resource_id=version_id,
                    request_id=request_id,
                    metadata={
                        "document_id": str(doc_id),
                        "version_no": 1,
                        "filename": validated.safe_filename,
                        "storage_version_id": stored.storage_version_id,
                    },
                )
                return await self._load_upload_result_by_version(uow.session, version_id), False
        except Exception:
            await self._storage.delete_object_version(stored.storage_key, stored.storage_version_id)
            raise

    async def upload_new_version(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        document_id: UUID,
        if_match: str | None,
        idempotency_key: str,
        raw_filename: str | None,
        raw_bytes: bytes,
        display_name: str | None,
        category: str | None,
        tags: list[str] | str | None,
        effective_from: datetime | None,
        effective_to: datetime | None,
        request_id: str,
    ) -> tuple[DocumentUploadResult, bool]:
        """Upload a subsequent immutable version of an existing active document."""
        expected_revision = parse_if_match_revision(if_match)
        validated = validate_upload_payload(raw_filename, raw_bytes)
        validate_effective_range(effective_from, effective_to)
        norm_tags = normalize_tags(tags)
        fallback_display = validated.safe_filename.rsplit(".", 1)[0]
        clean_display_name = (display_name or "").strip() or fallback_display
        clean_category = (category or "").strip() or "general"
        if len(clean_display_name) > 255 or len(clean_category) > 64:
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message="Document metadata field exceeds allowed length",
            )

        req_hash = compute_request_hash(
            {
                "document_id": str(document_id),
                "expected_revision": expected_revision,
                "filename": validated.safe_filename,
                "checksum": validated.checksum_sha256,
                "display_name": clean_display_name,
                "category": clean_category,
                "tags": norm_tags,
                "effective_from": effective_from.isoformat() if effective_from else None,
                "effective_to": effective_to.isoformat() if effective_to else None,
            }
        )

        # Preflight check before putting bytes into S3
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            replayed_ver_id = await self._check_existing_idempotency(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                operation="doc.upload_version",
                resource_key=f"doc:{document_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if replayed_ver_id is not None:
                return await self._load_upload_result_by_version(uow.session, replayed_ver_id), True

            doc_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, kb_id, status, revision
                        FROM public.documents
                        WHERE id = :document_id
                        """
                    ),
                    {"document_id": document_id},
                )
            ).mappings().first()
            if doc_row is None:
                raise AppError(
                    status_code=404,
                    code="DOCUMENT_NOT_FOUND",
                    message="Document not found",
                )
            if str(doc_row["status"]) != "active":
                raise AppError(
                    status_code=409,
                    code="DOCUMENT_WITHDRAWN",
                    message="Cannot upload a new version to a withdrawn document",
                )
            if int(doc_row["revision"]) != expected_revision:
                raise AppError(
                    status_code=409,
                    code="REVISION_CONFLICT",
                    message="Document was modified concurrently; refresh revision and retry",
                )

        storage_key = (
            f"tenants/{tenant_id}/projects/{project_id}/documents/{document_id}/{validated.safe_filename}"
        )
        stored: StoredObject = await self._storage.put_object(
            storage_key,
            io.BytesIO(validated.raw_bytes),
            validated.size_bytes,
            validated.canonical_mime,
        )

        version_id = uuid4()
        build_id = uuid4()
        job_id = uuid4()

        try:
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
                    operation="doc.upload_version",
                    resource_key=f"doc:{document_id}",
                    idempotency_key=idempotency_key,
                    request_hash=req_hash,
                )
                if hit is not None:
                    await self._storage.delete_object_version(
                        stored.storage_key, stored.storage_version_id
                    )
                    return await self._load_upload_result_by_version(
                        uow.session, hit.resource_ref_id
                    ), True

                locked_doc = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, kb_id, status, revision, latest_version_no
                            FROM public.documents
                            WHERE id = :document_id
                            FOR UPDATE
                            """
                        ),
                        {"document_id": document_id},
                    )
                ).mappings().first()
                if locked_doc is None:
                    raise AppError(
                        status_code=404,
                        code="DOCUMENT_NOT_FOUND",
                        message="Document not found",
                    )
                if str(locked_doc["status"]) != "active":
                    raise AppError(
                        status_code=409,
                        code="DOCUMENT_WITHDRAWN",
                        message="Cannot upload a new version to a withdrawn document",
                    )
                if int(locked_doc["revision"]) != expected_revision:
                    raise AppError(
                        status_code=409,
                        code="REVISION_CONFLICT",
                        message="Document was modified concurrently; refresh revision and retry",
                    )

                kb_id = UUID(str(locked_doc["kb_id"]))
                kb_row = await self._fetch_kb_row(uow.session, kb_id)
                generation_id = UUID(str(kb_row["active_generation_id"]))
                next_version_no = int(locked_doc["latest_version_no"]) + 1

                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_versions (
                            id, tenant_id, project_id, kb_id, document_id, version_no,
                            filename, mime_type, size_bytes, checksum_sha256,
                            storage_key, storage_version_id, display_name, category,
                            tags, effective_from, effective_to, status, scan_status, created_by
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id, :version_no,
                            :filename, :mime_type, :size_bytes, :checksum_sha256,
                            :storage_key, :storage_version_id, :display_name, :category,
                            CAST(:tags AS text[]), :effective_from, :effective_to,
                            'uploaded', 'pending', :created_by
                        )
                        """
                    ),
                    {
                        "id": version_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": document_id,
                        "version_no": next_version_no,
                        "filename": validated.safe_filename,
                        "mime_type": validated.canonical_mime,
                        "size_bytes": stored.size_bytes,
                        "checksum_sha256": stored.checksum_sha256,
                        "storage_key": stored.storage_key,
                        "storage_version_id": stored.storage_version_id,
                        "display_name": clean_display_name,
                        "category": clean_category,
                        "tags": norm_tags,
                        "effective_from": effective_from,
                        "effective_to": effective_to,
                        "created_by": ctx.user_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.documents
                        SET desired_version_id = :version_id,
                            latest_version_no = :version_no,
                            revision = revision + 1,
                            updated_at = now()
                        WHERE id = :document_id
                        """
                    ),
                    {
                        "version_id": version_id,
                        "version_no": next_version_no,
                        "document_id": document_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_builds (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_no, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, 1, 'queued'
                        )
                        """
                    ),
                    {
                        "id": build_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": document_id,
                        "version_id": version_id,
                        "generation_id": generation_id,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_processing_jobs (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_id, job_type, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, :build_id, 'ingest_version', 'queued'
                        )
                        """
                    ),
                    {
                        "id": job_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": document_id,
                        "version_id": version_id,
                        "generation_id": generation_id,
                        "build_id": build_id,
                    },
                )
                assert idem_id is not None
                await complete_idempotency_slot(
                    uow.session,
                    record_id=idem_id,
                    status_code=202,
                    resource_ref_type="document_version",
                    resource_ref_id=version_id,
                )
                await self._append_audit(
                    uow.session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    actor_id=ctx.user_id,
                    action="document_version.uploaded",
                    resource_type="document_version",
                    resource_id=version_id,
                    request_id=request_id,
                    metadata={
                        "document_id": str(document_id),
                        "version_no": next_version_no,
                        "filename": validated.safe_filename,
                        "storage_version_id": stored.storage_version_id,
                    },
                )
                return await self._load_upload_result_by_version(uow.session, version_id), False
        except Exception:
            await self._storage.delete_object_version(stored.storage_key, stored.storage_version_id)
            raise
