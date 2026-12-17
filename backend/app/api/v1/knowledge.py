"""Knowledge base, document ingestion intake, job tracking, chunk, and withdrawal endpoints."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import text

from app.access.dependencies import require_project_permission
from app.access.permissions import (
    PERM_PROJECT_AUDIT_READ,
    PERM_PROJECT_DOC_DELETE,
    PERM_PROJECT_DOC_UPLOAD,
    PERM_PROJECT_INSPECTION_APPLY,
    PERM_PROJECT_KB_MANAGE,
    PERM_PROJECT_KB_READ,
)
from app.access.service import VerifiedContext
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult, Page
from app.core.storage import S3ObjectStorage
from app.knowledge.inspection import InspectionPreview, inspect_report
from app.knowledge.ocr_review import (
    OcrReviewDecisionRequest,
    OcrReviewItem,
    OcrReviewService,
    SimulateOcrReviewRequest,
)
from app.knowledge.policies import Board, Preview, PreviewRequest, board, preview, version_text
from app.knowledge.schemas import (
    ChunkDetail,
    CreateIndexRebuildRequest,
    CreateKnowledgeBaseRequest,
    DocumentDetail,
    DocumentUploadResult,
    DocumentVersionSummary,
    IndexRebuildDetail,
    JobSummary,
    KnowledgeBaseDetail,
)
from app.knowledge.service import KnowledgeService
from app.knowledge.validation import read_upload_with_limit

router = APIRouter(prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}", tags=["knowledge"])

Editor = Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))]


def policy_scope(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    return ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    )


@router.get("/policies")
async def policy_board(request: Request, ctx: Editor) -> ApiResult[Board]:
    async with policy_scope(request, ctx) as uow:
        data = await board(uow.session)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/policies/versions/{version_id}")
async def read_policy(request: Request, ctx: Editor, version_id: UUID) -> ApiResult[str]:
    async with policy_scope(request, ctx) as uow:
        data = await version_text(uow.session, request.app.state.s3_storage, version_id)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/policies/preview")
async def policy_preview(request: Request, ctx: Editor, body: PreviewRequest) -> ApiResult[Preview]:
    async with policy_scope(request, ctx) as uow:
        data = await preview(uow.session, request.app.state.s3_storage, body)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/policies/gaps/{kb_id}/resolve")
async def resolve_gap(
    request: Request, ctx: Editor, kb_id: UUID, topic: str, hits: Annotated[int, Query(gt=0)]
) -> ApiResult[bool]:
    async with policy_scope(request, ctx) as uow:
        updated = await uow.session.scalar(
            text("""
            UPDATE public.knowledge_gaps SET handled=:hits, handled_by=:actor, handled_at=now()
            WHERE kb_id=:kb AND topic=:topic AND hits=:hits AND handled<hits RETURNING true
        """),
            {"kb": kb_id, "actor": ctx.user_id, "topic": topic, "hits": hits},
        )
        if not updated:
            raise AppError(status_code=409, code="SOURCE_CHANGED", message="待办已变更，请刷新")
        await uow.session.execute(
            text("""
                INSERT INTO public.audit_events (
                    tenant_id, project_id, actor_id, action,
                    resource_type, resource_id, result, request_id, metadata_json
                ) VALUES (
                    :tid, :pid, :actor_id, 'knowledge_gap.resolve',
                    'knowledge_base', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                )
            """),
            {
                "tid": ctx.tenant_id,
                "pid": ctx.project_id,
                "actor_id": ctx.user_id,
                "rid": kb_id,
                "req_id": request.state.request_id,
                "meta": json.dumps({"topic": topic, "hits": hits}),
            },
        )
    return ApiResult(data=True, request_id=request.state.request_id)


def get_ocr_review_service(request: Request) -> OcrReviewService:
    """Resolve or initialize OcrReviewService from app state."""
    service: OcrReviewService | None = getattr(request.app.state, "ocr_review_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = OcrReviewService(session_factory=session_factory)
        request.app.state.ocr_review_service = service
    return service


def get_knowledge_service(request: Request) -> KnowledgeService:
    """Resolve or initialize KnowledgeService from app state."""
    service: KnowledgeService | None = getattr(request.app.state, "knowledge_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        storage: S3ObjectStorage = request.app.state.s3_storage
        service = KnowledgeService(session_factory=session_factory, storage=storage)
        request.app.state.knowledge_service = service
    return service


def _require_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="Idempotency-Key header is required",
        )
    return idempotency_key.strip()


def _parse_optional_datetime(raw: str | None, field_name: str) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message=f"{field_name} must be a valid ISO-8601 timestamp",
        ) from exc


@router.post(
    "/knowledge-bases",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[KnowledgeBaseDetail],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def create_knowledge_base(
    request: Request,
    response: Response,
    body: CreateKnowledgeBaseRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_MANAGE))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[KnowledgeBaseDetail]:
    """Create a project-scoped knowledge base with an active index generation."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    key = _require_idempotency_key(idempotency_key)
    request_id = getattr(request.state, "request_id", "-")
    kb, replayed = await service.create_kb(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        idempotency_key=key,
        body=body,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=kb, request_id=request_id)


@router.get(
    "/knowledge-bases",
    response_model=ApiResult[Page[KnowledgeBaseDetail]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_knowledge_bases(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ApiResult[Page[KnowledgeBaseDetail]]:
    """List knowledge bases inside the project."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await service.list_kbs(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        cursor=cursor,
        page_size=page_size,
    )
    return ApiResult(data=page, request_id=request_id)


@router.get(
    "/knowledge-bases/{kb_id}",
    response_model=ApiResult[KnowledgeBaseDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_knowledge_base(
    request: Request,
    kb_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[KnowledgeBaseDetail]:
    """Get metadata for a single project knowledge base."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    kb = await service.get_kb(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
    )
    return ApiResult(data=kb, request_id=request_id)


@router.post(
    "/knowledge-bases/{kb_id}/documents",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ApiResult[DocumentUploadResult],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        413: {"model": ApiError},
        415: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def create_document(
    request: Request,
    response: Response,
    kb_id: UUID,
    file: Annotated[UploadFile, File(...)],
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    title: Annotated[str | None, Form()] = None,
    display_name: Annotated[str | None, Form()] = None,
    category: Annotated[str | None, Form()] = None,
    tags: Annotated[list[str] | None, Form()] = None,
    effective_from: Annotated[str | None, Form()] = None,
    effective_to: Annotated[str | None, Form()] = None,
) -> ApiResult[DocumentUploadResult]:
    """Upload a new logical document (v1) and enqueue asynchronous ingestion."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    key = _require_idempotency_key(idempotency_key)
    raw_bytes = await read_upload_with_limit(file)
    eff_from = _parse_optional_datetime(effective_from, "effective_from")
    eff_to = _parse_optional_datetime(effective_to, "effective_to")
    request_id = getattr(request.state, "request_id", "-")
    result, replayed = await service.create_document_and_upload(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        idempotency_key=key,
        raw_filename=file.filename,
        raw_bytes=raw_bytes,
        title=title,
        display_name=display_name,
        category=category,
        tags=tags,
        effective_from=eff_from,
        effective_to=eff_to,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=result, request_id=request_id)


@router.get(
    "/knowledge-bases/{kb_id}/documents",
    response_model=ApiResult[Page[DocumentDetail]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_documents(
    request: Request,
    kb_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    category: Annotated[str | None, Query()] = None,
    tag: Annotated[str | None, Query()] = None,
    doc_status: Annotated[str | None, Query(alias="status")] = None,
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ApiResult[Page[DocumentDetail]]:
    """List documents in a knowledge base with snapshot metadata filtering."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await service.list_documents(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        category=category.strip() if category else None,
        tag=tag.strip() if tag else None,
        status_filter=doc_status.strip() if doc_status else None,
        cursor=cursor,
        page_size=page_size,
    )
    return ApiResult(data=page, request_id=request_id)


@router.get(
    "/documents/{document_id}",
    response_model=ApiResult[DocumentDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_document(
    request: Request,
    document_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[DocumentDetail]:
    """Get logical document detail including published/desired snapshots and latest job."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    doc = await service.get_document(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        document_id=document_id,
    )
    return ApiResult(data=doc, request_id=request_id)


@router.get(
    "/documents/{document_id}/versions",
    response_model=ApiResult[Page[DocumentVersionSummary]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_document_versions(
    request: Request,
    document_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[Page[DocumentVersionSummary]]:
    """List immutable versions of a logical document."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await service.list_document_versions(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        document_id=document_id,
    )
    return ApiResult(data=page, request_id=request_id)


@router.post(
    "/documents/{document_id}/versions",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ApiResult[DocumentUploadResult],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        413: {"model": ApiError},
        415: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def upload_document_version(
    request: Request,
    response: Response,
    document_id: UUID,
    file: Annotated[UploadFile, File(...)],
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    display_name: Annotated[str | None, Form()] = None,
    category: Annotated[str | None, Form()] = None,
    tags: Annotated[list[str] | None, Form()] = None,
    effective_from: Annotated[str | None, Form()] = None,
    effective_to: Annotated[str | None, Form()] = None,
) -> ApiResult[DocumentUploadResult]:
    """Upload a subsequent immutable version using optimistic locking (If-Match)."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    key = _require_idempotency_key(idempotency_key)
    raw_bytes = await read_upload_with_limit(file)
    eff_from = _parse_optional_datetime(effective_from, "effective_from")
    eff_to = _parse_optional_datetime(effective_to, "effective_to")
    request_id = getattr(request.state, "request_id", "-")
    result, replayed = await service.upload_new_version(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        document_id=document_id,
        if_match=if_match,
        idempotency_key=key,
        raw_filename=file.filename,
        raw_bytes=raw_bytes,
        display_name=display_name,
        category=category,
        tags=tags,
        effective_from=eff_from,
        effective_to=eff_to,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=result, request_id=request_id)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def withdraw_document(
    request: Request,
    document_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_DELETE))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """Withdraw a document immediately, cancel jobs, and schedule S3 version purge."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    await service.withdraw_document(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        document_id=document_id,
        if_match=if_match,
        idempotency_key=idempotency_key.strip() if idempotency_key else None,
        request_id=request_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/jobs/{job_id}",
    response_model=ApiResult[JobSummary],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_job(
    request: Request,
    job_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[JobSummary]:
    """Get processing job status and error code."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    job = await service.get_job(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        job_id=job_id,
    )
    return ApiResult(data=job, request_id=request_id)


@router.post(
    "/jobs/{job_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ApiResult[JobSummary],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def retry_job(
    request: Request,
    response: Response,
    job_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[JobSummary]:
    """Create a fresh build + queued job to retry a failed/dead-letter ingestion job."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    key = _require_idempotency_key(idempotency_key)
    request_id = getattr(request.state, "request_id", "-")
    job, replayed = await service.retry_job(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        job_id=job_id,
        idempotency_key=key,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=job, request_id=request_id)


@router.get(
    "/documents/{document_id}/versions/{version_id}/chunks/{chunk_id}",
    response_model=ApiResult[ChunkDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_chunk(
    request: Request,
    document_id: UUID,
    version_id: UUID,
    chunk_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[ChunkDetail]:
    """Inspect a chunk for published or non-expired 30-day superseded history."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    chunk = await service.get_chunk(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        document_id=document_id,
        version_id=version_id,
        chunk_id=chunk_id,
    )
    return ApiResult(data=chunk, request_id=request_id)


@router.post(
    "/knowledge-bases/{kb_id}/index-rebuilds",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ApiResult[IndexRebuildDetail],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def create_index_rebuild(
    request: Request,
    response: Response,
    kb_id: UUID,
    body: CreateIndexRebuildRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_MANAGE))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[IndexRebuildDetail]:
    """Start shadow cross-dimension index rebuild or verified generation switch-back."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    key = _require_idempotency_key(idempotency_key)
    request_id = getattr(request.state, "request_id", "-")
    detail, replayed = await service.create_index_rebuild(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        idempotency_key=key,
        body=body,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=detail, request_id=request_id)


@router.get(
    "/knowledge-bases/{kb_id}/index-rebuilds/{rebuild_id}",
    response_model=ApiResult[IndexRebuildDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_index_rebuild(
    request: Request,
    kb_id: UUID,
    rebuild_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[IndexRebuildDetail]:
    """Get shadow rebuild or switch-back execution status."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    detail = await service.get_index_rebuild(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        rebuild_id=rebuild_id,
    )
    return ApiResult(data=detail, request_id=request_id)


@router.post("/knowledge-bases/{kb_id}/ocr-reviews/{review_id}/inspection")
async def review_inspection(
    request: Request,
    kb_id: UUID,
    review_id: UUID,
    ctx: Annotated[
        VerifiedContext, Depends(require_project_permission(PERM_PROJECT_INSPECTION_APPLY))
    ],
    confirmation: InspectionPreview | None = None,
) -> ApiResult[InspectionPreview]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        audit_scope="project",
        project_audit_allowed=PERM_PROJECT_AUDIT_READ in ctx.permissions,
    ) as uow:
        result = await inspect_report(
            uow.session, ctx, kb_id, review_id, confirmation, request.state.request_id
        )
    return ApiResult(data=result, request_id=request.state.request_id)


@router.get(
    "/knowledge-bases/{kb_id}/ocr-reviews",
    response_model=ApiResult[Page[OcrReviewItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_ocr_reviews(
    request: Request,
    kb_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    ocr_service: Annotated[OcrReviewService, Depends(get_ocr_review_service)],
) -> ApiResult[Page[OcrReviewItem]]:
    """List low-confidence OCR tasks awaiting or completed by human review."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await ocr_service.list_reviews(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
    )
    return ApiResult(data=page, request_id=request_id)


@router.post(
    "/knowledge-bases/{kb_id}/ocr-reviews/simulate",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[OcrReviewItem],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def simulate_ocr_review(
    request: Request,
    kb_id: UUID,
    body: SimulateOcrReviewRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))],
    ocr_service: Annotated[OcrReviewService, Depends(get_ocr_review_service)],
    kb_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[OcrReviewItem]:
    """Enqueue a sample low-confidence scanned PDF OCR task into the human review queue."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    item = await ocr_service.enqueue_sample_review(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        body=body,
        knowledge_service=kb_service,
        request_id=request_id,
    )
    return ApiResult(data=item, request_id=request_id)


@router.post(
    "/knowledge-bases/{kb_id}/ocr-reviews/{review_id}/decision",
    response_model=ApiResult[OcrReviewItem],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
    },
)
async def decide_ocr_review(
    request: Request,
    kb_id: UUID,
    review_id: UUID,
    body: OcrReviewDecisionRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DOC_UPLOAD))],
    ocr_service: Annotated[OcrReviewService, Depends(get_ocr_review_service)],
    kb_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> ApiResult[OcrReviewItem]:
    """Approve corrected OCR text to publish a searchable version, or reject the task."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    item = await ocr_service.decide_review(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        review_id=review_id,
        body=body,
        knowledge_service=kb_service,
        request_id=request_id,
    )
    return ApiResult(data=item, request_id=request_id)
