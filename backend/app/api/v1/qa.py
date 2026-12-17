"""Grounded QA query and private conversation history routes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.access.dependencies import get_access_service, require_project_permission
from app.access.permissions import PERM_PROJECT_QA_QUERY
from app.access.service import VerifiedContext
from app.core.db import create_session_factory
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.schemas import ApiError, ApiResult, Page
from app.model_gateway.gateway import ModelGatewayService
from app.qa.schemas import ConversationSummary, MessageItem, QueryBody, QueryData
from app.qa.service import QAService
from app.retrieval.hybrid import HybridRetrievalService

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}",
    tags=["qa"],
)
logger = get_logger(__name__)


def get_qa_service(request: Request) -> QAService:
    """Resolve or initialize QAService from app state."""
    service: QAService | None = getattr(request.app.state, "qa_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        access_service = get_access_service(request)
        gateway: ModelGatewayService | None = getattr(
            request.app.state, "model_gateway_service", None
        )
        if gateway is None:
            gateway = ModelGatewayService(
                session_factory=session_factory,
                settings=request.app.state.settings,
            )
            request.app.state.model_gateway_service = gateway
        retrieval = HybridRetrievalService(session_factory=session_factory, gateway=gateway)
        service = QAService(
            session_factory=session_factory,
            access_service=access_service,
            gateway=gateway,
            retrieval_service=retrieval,
        )
        request.app.state.qa_service = service
    return service


@router.post(
    "/query",
    response_model=ApiResult[QueryData],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
        429: {"model": ApiError},
    },
)
async def query_knowledge_base(
    request: Request,
    kb_id: UUID,
    body: QueryBody,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    qa_service: Annotated[QAService, Depends(get_qa_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[QueryData]:
    """Answer a question strictly from authorized KB evidence with traceable citations."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="Idempotency-Key header is required",
        )
    request_id = getattr(request.state, "request_id", "-")
    data = await qa_service.query(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        idempotency_key=idempotency_key.strip(),
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=data, request_id=request_id)


@router.post(
    "/query/stream",
    responses={
        200: {"content": {"text/event-stream": {}}},
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def stream_query_knowledge_base(
    request: Request,
    kb_id: UUID,
    body: QueryBody,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    qa_service: Annotated[QAService, Depends(get_qa_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> StreamingResponse:
    """Stream non-sensitive QA stages via SSE and emit answer deltas only post-verification."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="Idempotency-Key header is required",
        )
    resolved_key = idempotency_key.strip()
    tenant_id = ctx.tenant_id
    project_id = ctx.project_id
    request_id = getattr(request.state, "request_id", "-")

    async def _sse_generator() -> AsyncIterator[str]:
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        stream_started = time.perf_counter()
        first_stage_ms: int | None = None
        first_content_ms: int | None = None
        sse_chunk_size = 24

        async def _on_stage(stage: str, meta: dict[str, Any]) -> None:
            await queue.put(("stage", {"stage": stage, **meta}))

        async def _runner() -> None:
            try:
                result = await qa_service.query(
                    ctx=ctx,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    kb_id=kb_id,
                    idempotency_key=resolved_key,
                    body=body,
                    request_id=request_id,
                    on_stage=_on_stage,
                )
                await queue.put(("_result", result.model_dump(mode="json")))
            except AppError as exc:
                await queue.put(
                    (
                        "error",
                        {
                            "error": {
                                "code": exc.code,
                                "message": exc.message,
                                "details": exc.details,
                            },
                            "status_code": exc.status_code,
                            "request_id": request_id,
                        },
                    )
                )
            except Exception:  # noqa: BLE001
                await queue.put(
                    (
                        "error",
                        {
                            "error": {
                                "code": "INTERNAL_ERROR",
                                "message": "Internal server error",
                                "details": None,
                            },
                            "status_code": 500,
                            "request_id": request_id,
                        },
                    )
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(_runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                kind, payload = item
                if kind == "stage":
                    if first_stage_ms is None:
                        first_stage_ms = max(0, int((time.perf_counter() - stream_started) * 1000))
                    yield f"event: stage\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif kind == "error":
                    yield f"event: error\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    break
                elif kind == "_result":
                    answer_text = str(payload.get("answer") or "")
                    if answer_text:
                        for idx in range(0, len(answer_text), sse_chunk_size):
                            if first_content_ms is None:
                                first_content_ms = max(
                                    0, int((time.perf_counter() - stream_started) * 1000)
                                )
                            delta_chunk = answer_text[idx : idx + sse_chunk_size]
                            yield (
                                "event: delta\ndata: "
                                f"{json.dumps({'delta': delta_chunk}, ensure_ascii=False)}\n\n"
                            )
                            await asyncio.sleep(0)
                    if first_content_ms is None:
                        first_content_ms = max(
                            0, int((time.perf_counter() - stream_started) * 1000)
                        )
                    total_ms = max(0, int((time.perf_counter() - stream_started) * 1000))
                    stream_metrics = {
                        "delivery_mode": "post_verification_chunked",
                        "chunk_size_chars": sse_chunk_size,
                        "first_stage_ms": first_stage_ms,
                        "first_content_ms": first_content_ms,
                        "total_ms": total_ms,
                    }
                    logger.info(
                        "qa_stream_completed",
                        tenant_id=str(tenant_id),
                        project_id=str(project_id),
                        kb_id=str(kb_id),
                        request_id=request_id,
                        delivery_mode="post_verification_chunked",
                        first_stage_ms=first_stage_ms,
                        first_content_ms=first_content_ms,
                        total_ms=total_ms,
                        answer_chars=len(answer_text),
                    )
                    final_payload = {
                        "data": payload,
                        "request_id": request_id,
                        "stream_metrics": stream_metrics,
                    }
                    yield (
                        f"event: final\ndata: {json.dumps(final_payload, ensure_ascii=False)}\n\n"
                    )
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/conversations",
    response_model=ApiResult[Page[ConversationSummary]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_conversations(
    request: Request,
    kb_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    qa_service: Annotated[QAService, Depends(get_qa_service)],
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ApiResult[Page[ConversationSummary]]:
    """List current user's private QA conversations in the knowledge base."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await qa_service.list_conversations(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        page_size=page_size,
    )
    return ApiResult(data=page, request_id=request_id)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=ApiResult[Page[MessageItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_conversation_messages(
    request: Request,
    kb_id: UUID,
    conversation_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    qa_service: Annotated[QAService, Depends(get_qa_service)],
) -> ApiResult[Page[MessageItem]]:
    """List messages of an owner-private conversation (hiding withdrawn answers)."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await qa_service.list_conversation_messages(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        kb_id=kb_id,
        conversation_id=conversation_id,
    )
    return ApiResult(data=page, request_id=request_id)
