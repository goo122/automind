"""Authenticated enterprise feed and outbound CRM handoff."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text

from app.access.dependencies import require_project_permission
from app.access.permissions import (
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_META_READ,
    PERM_PROJECT_QA_QUERY,
)
from app.access.service import VerifiedContext
from app.agent.inbox import collect, eligible
from app.analytics.disposition import BEIJING
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiResult
from app.enterprise import (
    ENTRY,
    Balance,
    Batch,
    Dispatch,
    FollowUp,
    Overview,
    Receipt,
    Record,
    SyncResult,
    WriteRequest,
    WriteState,
    balance,
    conflict,
    latest,
    lock,
    matches,
    sync,
)

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/enterprise", tags=["enterprise"]
)
Manager = Annotated[
    VerifiedContext, Depends(require_project_permission(PERM_PROJECT_MEMBER_MANAGE_REGULAR))
]


def scope(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    return ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        user_id=ctx.user_id,
    )


def admin(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    if ctx.project_role != "project_admin":
        raise AppError(
            status_code=403, code="ACTION_FORBIDDEN", message="仅业务线管理员可管理接入。"
        )
    return scope(request, ctx)


@router.post("/sync")
async def receive(request: Request, ctx: Manager, body: Batch) -> ApiResult[SyncResult]:
    async with admin(request, ctx) as uow:
        result = await sync(uow.session, ctx, body)
    return ApiResult(data=result, request_id=request.state.request_id)


@router.get("")
async def overview(
    request: Request, ctx: Manager, stream: str = "", offset: int = Query(0, ge=0)
) -> ApiResult[Overview]:
    async with admin(request, ctx) as uow:
        db = uow.session
        cursors = {
            r.stream: r.last
            for r in await db.execute(
                text("""
            SELECT stream,max(seq) AS last FROM public.enterprise_events GROUP BY stream
        """)
            )
        }
        rows = []
        for r in await db.execute(
            text("""
            SELECT * FROM (
                SELECT DISTINCT ON (stream,external_id) * FROM public.enterprise_events
                WHERE :stream='' OR stream=:stream ORDER BY stream,external_id,seq DESC
            ) s ORDER BY received_at DESC,stream,seq DESC LIMIT 30 OFFSET :offset
        """),
            {"stream": stream, "offset": offset},
        ):
            item = ENTRY.validate_python(r.payload)
            rows.append(
                Record(
                    seq=r.seq,
                    row=item,
                    actor=r.actor,
                    received_at=r.received_at,
                    matched=await matches(db, item),
                )
            )
        writes = [
            WriteState.model_validate(w)
            for w in (
                await db.execute(
                    text("""
            SELECT * FROM public.crm_outbox ORDER BY updated_at DESC LIMIT 50
        """)
                )
            ).mappings()
        ]
    return ApiResult(
        data=Overview(cursors=cursors, rows=rows, writes=writes),
        request_id=request.state.request_id,
    )


@router.get("/balance/{stream}")
async def reconcile(request: Request, ctx: Manager, stream: str) -> ApiResult[Balance]:
    async with admin(request, ctx) as uow:
        await lock(uow.session)
        result = await balance(uow.session, stream)
    return ApiResult(data=result, request_id=request.state.request_id)


@router.post("/writes")
async def queue(request: Request, ctx: Manager, body: WriteRequest) -> ApiResult[WriteState]:
    async with admin(request, ctx) as uow:
        db = uow.session
        await lock(db)
        params = {
            **body.model_dump(),
            "tid": ctx.tenant_id,
            "pid": ctx.project_id,
            "uid": ctx.user_id,
        }
        row = (
            (await db.execute(text("SELECT * FROM public.crm_outbox WHERE id=:id"), params))
            .mappings()
            .first()
        )
        if row:
            if WriteRequest.model_validate({k: row[k] for k in body.model_dump()}) != body:
                raise conflict("同一回写编号的内容不一致。")
        else:
            current = await latest(db, "crm.followup", body.external_id)
            if not current or current.seq != body.expected or not isinstance(current.row, FollowUp):
                raise conflict("源记录已变化，请刷新后核对。")
            if (
                current.row.status == "closed"
                or current.row.status == body.target
                or body.target == "new"
            ):
                raise conflict("跟进状态只能前进。")
            if await db.scalar(
                text("""
                SELECT 1 FROM public.crm_outbox WHERE external_id=:external_id
                AND state IN ('pending','failed')
            """),
                params,
            ):
                raise conflict("该跟进已有未完成的回写。")
            row = (
                (
                    await db.execute(
                        text("""
                INSERT INTO public.crm_outbox
                    (tenant_id,project_id,id,external_id,expected,target,actor)
                VALUES (:tid,:pid,:id,:external_id,:expected,:target,:uid) RETURNING *
            """),
                        params,
                    )
                )
                .mappings()
                .one()
            )
    return ApiResult(data=WriteState.model_validate(row), request_id=request.state.request_id)


@router.get("/pending")
async def pending(request: Request, ctx: Manager) -> ApiResult[list[WriteState]]:
    async with admin(request, ctx) as uow:
        rows = (
            await uow.session.execute(
                text("""
            SELECT w.* FROM public.crm_outbox w
            JOIN public.project_memberships pm ON pm.user_id=w.actor AND pm.project_id=w.project_id
                AND pm.tenant_id=w.tenant_id AND pm.status='active' AND pm.role='project_admin'
            WHERE w.state='pending' ORDER BY w.updated_at LIMIT 100
        """)
            )
        ).mappings()
        data = [WriteState.model_validate(r) for r in rows]
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/writes/{key}/failure")
async def failure(
    request: Request, ctx: Manager, key: UUID, body: Receipt
) -> ApiResult[WriteState]:
    async with admin(request, ctx) as uow:
        row = (
            (
                await uow.session.execute(
                    text("""
            UPDATE public.crm_outbox SET state='failed',reason=:error,updated_at=clock_timestamp()
            WHERE id=:id AND state='pending' AND attempts=:attempt RETURNING *
        """),
                    {"id": key, **body.model_dump()},
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise conflict("该回写尝试已结束。")
    return ApiResult(data=WriteState.model_validate(row), request_id=request.state.request_id)


@router.post("/writes/{key}/retry")
async def retry(request: Request, ctx: Manager, key: UUID, attempt: int) -> ApiResult[WriteState]:
    async with admin(request, ctx) as uow:
        await lock(uow.session)
        row = (
            (
                await uow.session.execute(
                    text("""
            UPDATE public.crm_outbox SET state='pending',reason='',updated_at=clock_timestamp(),
                attempts=attempts+1 WHERE id=:id AND state='failed' AND attempts=:attempt
                RETURNING *
        """),
                    {"id": key, "attempt": attempt},
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise conflict("当前版本无法重试，请核对源记录。")
    return ApiResult(data=WriteState.model_validate(row), request_id=request.state.request_id)


@router.get("/messages")
async def dispatch(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
) -> ApiResult[Dispatch]:
    async with scope(request, ctx) as uow:
        db = uow.session
        profile = await db.scalar(
            text("""
            SELECT payload FROM (
                SELECT DISTINCT ON(external_id) payload FROM public.enterprise_events
                WHERE stream='directory.member' ORDER BY external_id,seq DESC
            ) m WHERE payload->>'user_id'=:uid AND payload->>'role'=:role
                AND payload->>'active'='true'
        """),
            {"uid": str(ctx.user_id), "role": ctx.project_role},
        )
        if not profile:
            raise AppError(
                status_code=403, code="NO_MAPPING", message="当前人员没有有效的组织和角色映射。"
            )
        items = await collect(db, ctx, datetime.now(BEIJING), eligible(ctx))
        tasks: list[str] = []
        approvals: list[str] = []
        for k, v in items.items():
            if v and v.stage != "done" and v.actionable:
                (approvals if k.startswith("approval:") else tasks).append(k)
        reports = []
        if PERM_PROJECT_QA_QUERY in ctx.permissions:
            reports = list(
                (
                    await db.scalars(
                        text("""
                SELECT id FROM public.business_reports WHERE published_at IS NOT NULL
                AND (:manager OR kind NOT IN ('ai','delivery')) ORDER BY published_at DESC LIMIT 30
            """),
                        {"manager": ctx.project_role == "project_admin"},
                    )
                ).all()
            )
        result = Dispatch(
            organization=profile["organization"],
            external_id=profile["external_id"],
            tasks=tasks,
            approvals=approvals,
            reports=reports,
        )
    return ApiResult(data=result, request_id=request.state.request_id)
