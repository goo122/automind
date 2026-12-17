"""Job retry, document withdrawal, and index generation rebuild operations."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.access.service import VerifiedContext, parse_if_match_revision
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import (
    acquire_idempotency_slot,
    complete_idempotency_slot,
    compute_request_hash,
)
from app.dr.service import record_ledger_in_session
from app.knowledge.base import KnowledgeServiceBase
from app.knowledge.mappers import _row_to_job, _row_to_rebuild
from app.knowledge.schemas import CreateIndexRebuildRequest, IndexRebuildDetail, JobSummary


class KnowledgeLifecycleMixin(KnowledgeServiceBase):
    """State-mutating lifecycle workflows for jobs, documents, and index generations."""

    async def retry_job(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        job_id: UUID,
        idempotency_key: str,
        request_id: str,
    ) -> tuple[JobSummary, bool]:
        """Enqueue a new build and job for a failed/dead_letter document processing job."""
        req_hash = compute_request_hash({"job_id": str(job_id)})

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
                operation="job.retry",
                resource_key=f"job:{job_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                replayed = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, tenant_id, project_id, kb_id, document_id, version_id,
                                   generation_id, build_id, job_type, status, attempt, max_attempts,
                                   lease_epoch, error_code, error_message,
                                   created_at, updated_at, finished_at
                            FROM public.document_processing_jobs
                            WHERE id = :id
                            """
                        ),
                        {"id": hit.resource_ref_id},
                    )
                ).mappings().first()
                assert replayed is not None
                return _row_to_job(replayed), True

            job_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT j.id, j.kb_id, j.document_id, j.version_id, j.generation_id,
                               j.job_type, j.status, d.status AS doc_status
                        FROM public.document_processing_jobs AS j
                        JOIN public.documents AS d ON d.id = j.document_id
                        WHERE j.id = :job_id
                        FOR UPDATE OF j
                        """
                    ),
                    {"job_id": job_id},
                )
            ).mappings().first()
            if job_row is None:
                raise AppError(
                    status_code=404,
                    code="JOB_NOT_FOUND",
                    message="Processing job not found",
                )
            if str(job_row["doc_status"]) != "active":
                raise AppError(
                    status_code=409,
                    code="DOCUMENT_WITHDRAWN",
                    message="Cannot retry job for a withdrawn document",
                )
            if str(job_row["status"]) not in ("failed", "dead_letter"):
                raise AppError(
                    status_code=409,
                    code="JOB_NOT_RETRYABLE",
                    message=f"Job in status '{job_row['status']}' cannot be retried",
                )

            version_id = UUID(str(job_row["version_id"]))
            generation_id = UUID(str(job_row["generation_id"]))
            kb_id = UUID(str(job_row["kb_id"]))
            document_id = UUID(str(job_row["document_id"]))

            max_build_no = (
                await uow.session.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(build_no), 0)
                        FROM public.document_builds
                        WHERE version_id = :version_id AND generation_id = :generation_id
                        """
                    ),
                    {"version_id": version_id, "generation_id": generation_id},
                )
            ).scalar_one()

            new_build_id = uuid4()
            new_job_id = uuid4()
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.document_builds (
                        id, tenant_id, project_id, kb_id, document_id,
                        version_id, generation_id, build_no, status
                    ) VALUES (
                        :id, :tenant_id, :project_id, :kb_id, :document_id,
                        :version_id, :generation_id, :build_no, 'queued'
                    )
                    """
                ),
                {
                    "id": new_build_id,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "kb_id": kb_id,
                    "document_id": document_id,
                    "version_id": version_id,
                    "generation_id": generation_id,
                    "build_no": int(max_build_no) + 1,
                },
            )
            new_job_row = (
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_processing_jobs (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_id, job_type, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, :build_id, :job_type, 'queued'
                        )
                        RETURNING id, tenant_id, project_id, kb_id, document_id, version_id,
                                  generation_id, build_id, job_type, status, attempt, max_attempts,
                                  lease_epoch, error_code, error_message,
                                  created_at, updated_at, finished_at
                        """
                    ),
                    {
                        "id": new_job_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "document_id": document_id,
                        "version_id": version_id,
                        "generation_id": generation_id,
                        "build_id": new_build_id,
                        "job_type": str(job_row["job_type"]),
                    },
                )
            ).mappings().one()
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_versions
                    SET status = 'uploaded'
                    WHERE id = :version_id AND status = 'failed'
                    """
                ),
                {"version_id": version_id},
            )
            assert idem_id is not None
            await complete_idempotency_slot(
                uow.session,
                record_id=idem_id,
                status_code=202,
                resource_ref_type="document_processing_job",
                resource_ref_id=new_job_id,
            )
            await self._append_audit(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                action="document_job.retried",
                resource_type="document_processing_job",
                resource_id=new_job_id,
                request_id=request_id,
                metadata={"previous_job_id": str(job_id), "build_id": str(new_build_id)},
            )
            return _row_to_job(new_job_row), False

    async def withdraw_document(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        document_id: UUID,
        if_match: str | None,
        idempotency_key: str | None,
        request_id: str,
    ) -> None:
        """Immediately tomb-stone a document, cancel active jobs, and enqueue S3 purges."""
        expected_revision = parse_if_match_revision(if_match)
        req_hash = compute_request_hash(
            {"document_id": str(document_id), "expected_revision": expected_revision}
        )

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            idem_id: UUID | None = None
            if idempotency_key is not None:
                idem_id, hit = await acquire_idempotency_slot(
                    uow.session,
                    scope_level="project",
                    tenant_id=tenant_id,
                    project_id=project_id,
                    actor_id=ctx.user_id,
                    operation="doc.withdraw",
                    resource_key=f"doc:{document_id}",
                    idempotency_key=idempotency_key,
                    request_hash=req_hash,
                )
                if hit is not None:
                    return

            doc_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, status, revision
                        FROM public.documents
                        WHERE id = :document_id
                        FOR UPDATE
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
                if int(doc_row["revision"]) != expected_revision:
                    raise AppError(
                        status_code=409,
                        code="REVISION_CONFLICT",
                        message="Document revision does not match current withdrawn state",
                    )
                if idem_id is not None:
                    await complete_idempotency_slot(
                        uow.session,
                        record_id=idem_id,
                        status_code=204,
                        resource_ref_type="document",
                        resource_ref_id=document_id,
                    )
                return

            if int(doc_row["revision"]) != expected_revision:
                raise AppError(
                    status_code=409,
                    code="REVISION_CONFLICT",
                    message="Document was modified concurrently; refresh revision and retry",
                )

            await uow.session.execute(
                text(
                    """
                    UPDATE public.documents
                    SET status = 'withdrawn',
                        published_version_id = NULL,
                        desired_version_id = NULL,
                        withdrawn_by = :actor_id,
                        withdrawn_at = now(),
                        revision = revision + 1,
                        updated_at = now()
                    WHERE id = :document_id
                    """
                ),
                {"actor_id": ctx.user_id, "document_id": document_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_versions
                    SET status = 'withdrawn'
                    WHERE document_id = :document_id
                      AND status <> 'purged'
                    """
                ),
                {"document_id": document_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_builds
                    SET status = 'withdrawn',
                        finished_at = COALESCE(finished_at, now())
                    WHERE document_id = :document_id
                      AND status <> 'purged'
                    """
                ),
                {"document_id": document_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_processing_jobs
                    SET status = 'cancelled',
                        finished_at = COALESCE(finished_at, now()),
                        updated_at = now()
                    WHERE document_id = :document_id
                      AND status IN ('queued', 'running')
                    """
                ),
                {"document_id": document_id},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.purge_tasks (
                        tenant_id, project_id, document_id, version_id,
                        storage_key, storage_version_id, status
                    )
                    SELECT dv.tenant_id, dv.project_id, dv.document_id, dv.id,
                           dv.storage_key, dv.storage_version_id, 'pending'
                    FROM public.document_versions AS dv
                    WHERE dv.document_id = :document_id
                      AND dv.status <> 'purged'
                    ON CONFLICT (storage_key, storage_version_id) DO NOTHING
                    """
                ),
                {"document_id": document_id},
            )
            await uow.session.execute(
                text(
                    """
                    SELECT public.app_propagate_document_withdrawal(
                        :tenant_id, :project_id, :document_id
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "document_id": document_id,
                },
            )
            if idem_id is not None:
                await complete_idempotency_slot(
                    uow.session,
                    record_id=idem_id,
                    status_code=204,
                    resource_ref_type="document",
                    resource_ref_id=document_id,
                )
            await self._append_audit(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                action="document.withdrawn",
                resource_type="document",
                resource_id=document_id,
                request_id=request_id,
                metadata={"document_id": str(document_id)},
            )
            await record_ledger_in_session(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                event_type="doc_withdrawn",
                target_id=document_id,
                actor_id=ctx.user_id,
                summary={"document_id": str(document_id)},
                dr_ledger_path=get_settings().dr_ledger_path,
            )

    async def create_index_rebuild(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        idempotency_key: str,
        body: CreateIndexRebuildRequest,
        request_id: str,
    ) -> tuple[IndexRebuildDetail, bool]:
        """Enqueue shadow cross-dimension index rebuild or verified switch-back."""
        req_hash = compute_request_hash(
            {
                "kb_id": str(kb_id),
                "action": body.action,
                "embedding_space_id": (
                    str(body.embedding_space_id) if body.embedding_space_id else None
                ),
                "target_generation_id": (
                    str(body.target_generation_id) if body.target_generation_id else None
                ),
            }
        )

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
                operation="kb.index_rebuild",
                resource_key=f"kb:{kb_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                replayed = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, tenant_id, project_id, kb_id, source_generation_id,
                                   target_generation_id, action, status, total_docs, built_docs,
                                   error_code, error_message, created_at, updated_at, finished_at
                            FROM public.index_rebuilds
                            WHERE id = :id
                            """
                        ),
                        {"id": hit.resource_ref_id},
                    )
                ).mappings().one()
                return _row_to_rebuild(replayed), True

            kb_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, active_generation_id
                        FROM public.knowledge_bases
                        WHERE id = :kb_id AND status = 'active'
                        FOR UPDATE
                        """
                    ),
                    {"kb_id": kb_id},
                )
            ).mappings().first()
            if kb_row is None or kb_row["active_generation_id"] is None:
                raise AppError(
                    status_code=404,
                    code="KB_NOT_FOUND",
                    message="Knowledge base not found or lacks active generation",
                )
            source_gen_id = UUID(str(kb_row["active_generation_id"]))

            if body.action == "rebuild":
                if body.embedding_space_id is None:
                    raise AppError(
                        status_code=422,
                        code="INVALID_INPUT",
                        message="embedding_space_id is required when action is 'rebuild'",
                    )
                space_ok = (
                    await uow.session.execute(
                        text(
                            "SELECT id FROM public.embedding_spaces "
                            "WHERE id = :sid AND status = 'active'"
                        ),
                        {"sid": body.embedding_space_id},
                    )
                ).scalar_one_or_none()
                if space_ok is None:
                    raise AppError(
                        status_code=404,
                        code="MODEL_PROFILE_NOT_FOUND",
                        message="Target embedding space not found or inactive",
                    )
                max_gen_no = (
                    await uow.session.execute(
                        text(
                            "SELECT COALESCE(MAX(generation_no), 0) "
                            "FROM public.index_generations WHERE kb_id = :kb_id"
                        ),
                        {"kb_id": kb_id},
                    )
                ).scalar_one()
                target_gen_id = uuid4()
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.index_generations (
                            id, tenant_id, project_id, kb_id, generation_no,
                            embedding_space_id, chunking_profile, tokenizer_version, status
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :generation_no,
                            :embedding_space_id, 'automotive_v1', 'auto_tok_v1', 'building'
                        )
                        """
                    ),
                    {
                        "id": target_gen_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "generation_no": int(max_gen_no) + 1,
                        "embedding_space_id": body.embedding_space_id,
                    },
                )
            else:
                if body.target_generation_id is None:
                    raise AppError(
                        status_code=422,
                        code="INVALID_INPUT",
                        message="target_generation_id is required when action is 'switch_back'",
                    )
                gen_row = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, status
                            FROM public.index_generations
                            WHERE id = :gid AND kb_id = :kb_id
                            """
                        ),
                        {"gid": body.target_generation_id, "kb_id": kb_id},
                    )
                ).mappings().first()
                if gen_row is None:
                    raise AppError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Target index generation not found in this knowledge base",
                    )
                target_gen_id = UUID(str(gen_row["id"]))

            active_docs = (
                await uow.session.execute(
                    text(
                        """
                        SELECT count(*)::integer
                        FROM public.documents
                        WHERE kb_id = :kb_id
                          AND status = 'active'
                          AND published_version_id IS NOT NULL
                        """
                    ),
                    {"kb_id": kb_id},
                )
            ).scalar_one()

            rebuild_id = uuid4()
            try:
                async with uow.session.begin_nested():
                    row = (
                        await uow.session.execute(
                            text(
                                """
                                INSERT INTO public.index_rebuilds (
                                    id, tenant_id, project_id, kb_id,
                                    source_generation_id, target_generation_id,
                                    action, status, total_docs, built_docs, requested_by
                                ) VALUES (
                                    :id, :tenant_id, :project_id, :kb_id,
                                    :src_gen, :tgt_gen,
                                    :action, 'queued', :total_docs, 0, :requested_by
                                )
                                RETURNING id, tenant_id, project_id, kb_id,
                                          source_generation_id, target_generation_id,
                                          action, status, total_docs, built_docs,
                                          error_code, error_message,
                                          created_at, updated_at, finished_at
                                """
                            ),
                            {
                                "id": rebuild_id,
                                "tenant_id": tenant_id,
                                "project_id": project_id,
                                "kb_id": kb_id,
                                "src_gen": source_gen_id,
                                "tgt_gen": target_gen_id,
                                "action": body.action,
                                "total_docs": int(active_docs),
                                "requested_by": ctx.user_id,
                            },
                        )
                    ).mappings().one()
            except IntegrityError as exc:
                raise AppError(
                    status_code=409,
                    code="REBUILD_IN_PROGRESS",
                    message="An index rebuild or switch-back is already active for this KB",
                ) from exc

            assert idem_id is not None
            await complete_idempotency_slot(
                uow.session,
                record_id=idem_id,
                status_code=202,
                resource_ref_type="index_rebuild",
                resource_ref_id=rebuild_id,
            )
            await self._append_audit(
                uow.session,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                action="knowledge_base.rebuild_requested",
                resource_type="index_rebuild",
                resource_id=rebuild_id,
                request_id=request_id,
                metadata={
                    "kb_id": str(kb_id),
                    "action": body.action,
                    "target_generation_id": str(target_gen_id),
                },
            )
            return _row_to_rebuild(row), False

    async def get_index_rebuild(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        rebuild_id: UUID,
    ) -> IndexRebuildDetail:
        """Fetch status of a shadow rebuild or switch-back task."""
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
                        SELECT id, tenant_id, project_id, kb_id, source_generation_id,
                               target_generation_id, action, status, total_docs, built_docs,
                               error_code, error_message, created_at, updated_at, finished_at
                        FROM public.index_rebuilds
                        WHERE id = :rebuild_id AND kb_id = :kb_id
                        """
                    ),
                    {"rebuild_id": rebuild_id, "kb_id": kb_id},
                )
            ).mappings().first()
        if row is None:
            raise AppError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Index rebuild task not found",
            )
        return _row_to_rebuild(row)
