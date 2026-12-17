"""Scan personal tasks or acknowledge one exact notification revision."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.access.dependencies import require_project_permission
from app.access.permissions import PERM_PROJECT_META_READ
from app.access.service import VerifiedContext
from app.agent.dispatch import DispatchAction
from app.agent.inbox import Inbox, Receipt, scan
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.schemas import ApiResult

router = APIRouter(prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/inbox", tags=["inbox"])


class BatchReceiptRequest(BaseModel):
    receipts: list[Receipt] = Field(min_length=1, max_length=200)


@router.post("/dispatch")
async def handle_assignment(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
    body: DispatchAction,
) -> ApiResult[Inbox]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        user_id=ctx.user_id,
    ) as uow:
        data = await scan(uow.session, ctx, action=body)
        await uow.session.execute(
            text("""
            INSERT INTO public.audit_events (tenant_id, project_id, actor_id, action,
                resource_type, resource_id, result, request_id, metadata_json)
            VALUES (:tid,:pid,:uid,:action,'task_inbox',:uid,'succeeded',:rid,CAST(:meta AS jsonb))
        """),
            dict(
                tid=ctx.tenant_id,
                pid=ctx.project_id,
                uid=ctx.user_id,
                action="inbox." + body.action,
                rid=request.state.request_id,
                meta=body.model_dump_json(),
            ),
        )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/scan")
async def scan_inbox(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
    receipt: Receipt | None = None,
) -> ApiResult[Inbox]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        user_id=ctx.user_id,
    ) as uow:
        data = await scan(uow.session, ctx, receipt)
        if receipt is not None:
            await uow.session.execute(
                text("""
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tid, :pid, :actor_id, 'inbox.acknowledge',
                        'task_inbox', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                    )
                """),
                {
                    "tid": ctx.tenant_id,
                    "pid": ctx.project_id,
                    "actor_id": ctx.user_id,
                    "rid": ctx.user_id,
                    "req_id": request.state.request_id,
                    "meta": json.dumps({"key": receipt.key, "revision": receipt.revision}),
                },
            )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/acknowledge-batch")
async def acknowledge_inbox_batch(
    request: Request,
    body: BatchReceiptRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
) -> ApiResult[Inbox]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        user_id=ctx.user_id,
    ) as uow:
        data = await scan(uow.session, ctx, None, receipts=body.receipts)
        await uow.session.execute(
            text("""
                INSERT INTO public.audit_events (
                    tenant_id, project_id, actor_id, action,
                    resource_type, resource_id, result, request_id, metadata_json
                ) VALUES (
                    :tid, :pid, :actor_id, 'inbox.acknowledge_batch',
                    'task_inbox', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                )
            """),
            {
                "tid": ctx.tenant_id,
                "pid": ctx.project_id,
                "actor_id": ctx.user_id,
                "rid": ctx.user_id,
                "req_id": request.state.request_id,
                "meta": json.dumps({"count": len(body.receipts)}),
            },
        )
    return ApiResult(data=data, request_id=request.state.request_id)
