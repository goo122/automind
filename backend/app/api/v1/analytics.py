"""Read-only automotive Text2SQL analytics API endpoints."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.dependencies import get_access_service, require_project_permission
from app.access.permissions import (
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_DISPOSITION_READ,
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_META_READ,
    PERM_PROJECT_QA_QUERY,
)
from app.access.service import VerifiedContext
from app.analytics.auction_weekly import (
    AuctionWeeklyComparison,
    AuctionWeeklyDeals,
    WeeklyDimension,
    WeeklyPeriod,
    closed_weeks,
    compare_auction_weeks,
    list_auction_week_deals,
)
from app.analytics.dashboard import Dashboard, dashboard
from app.analytics.disposition import BEIJING, get_coverage
from app.analytics.insights import (
    Feedback,
    InsightDecision,
    Insights,
    Metric,
    record,
    report,
    review,
)
from app.analytics.report_export import Format, download
from app.analytics.reports import (
    BusinessReport,
    GenerateReport,
    Kind,
    ReportLibrary,
    generate,
    next_run,
)
from app.analytics.schemas import (
    AnalyticsCatalogData,
    AnalyticsOverviewData,
    Text2SqlRequest,
    Text2SqlResult,
)
from app.analytics.service import Text2SqlService
from app.core.db import ScopedUnitOfWork, create_engine, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult
from app.model_gateway.gateway import ModelGatewayService

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/analytics",
    tags=["analytics"],
)
WeeklyReader = Annotated[
    VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))
]


def _weekly_scope(request: Request, ctx: VerifiedContext, *, analytics: bool) -> ScopedUnitOfWork:
    engine = (request.app.state.analytics_db_engine if analytics else request.app.state.db_engine)
    return ScopedUnitOfWork(
        create_session_factory(engine), user_id=ctx.user_id,
        tenant_id=ctx.tenant_id, project_id=ctx.project_id,
    )


def _decision_scope(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    if not {PERM_PROJECT_AGENT_WORK_ORDER_CREATE, PERM_PROJECT_DISPOSITION_READ} <= ctx.permissions:
        raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="需要库存和售后权限")
    return _weekly_scope(request, ctx, analytics=False)


def is_report_manager(ctx: VerifiedContext) -> bool:
    return PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions


def require_manager(ctx: VerifiedContext) -> None:
    if not is_report_manager(ctx):
        raise AppError(
            status_code=403, code="ACTION_FORBIDDEN", message="仅业务线管理员可管理报告。"
        )


async def _write_report_audit(
    session: AsyncSession,
    *,
    ctx: VerifiedContext,
    action: str,
    resource_id: UUID,
    request_id: str,
    meta: dict[str, object],
) -> None:
    await session.execute(
        text("""
            INSERT INTO public.audit_events (
                tenant_id, project_id, actor_id, action,
                resource_type, resource_id, result, request_id, metadata_json
            ) VALUES (
                :tid, :pid, :actor_id, :action,
                'business_report', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
            )
        """),
        {
            "tid": ctx.tenant_id,
            "pid": ctx.project_id,
            "actor_id": ctx.user_id,
            "action": action,
            "rid": resource_id,
            "req_id": request_id,
            "meta": json.dumps(meta),
        },
    )


_VISIBLE = """SELECT * FROM public.business_reports
    WHERE (:manager OR (published_at IS NOT NULL AND kind NOT IN ('ai','delivery')))"""


@router.get("/reports")
async def reports(
    request: Request, ctx: WeeklyReader, offset: int = Query(0, ge=0)
) -> ApiResult[ReportLibrary]:
    manager = is_report_manager(ctx)
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        rows = (
            await uow.session.execute(
                text(_VISIBLE + " ORDER BY generated_at DESC,id LIMIT 30 OFFSET :offset"),
                {"manager": manager, "offset": offset},
            )
        ).mappings()
        schedules = {}
        if manager:
            schedules = {
                r.kind: r.next_run
                for r in await uow.session.execute(
                    text(
                        "SELECT kind,next_run FROM public.report_schedules "
                        "WHERE next_run IS NOT NULL"
                    )
                )
            }
        data = ReportLibrary(
            manager=manager,
            schedules=schedules,
            reports=[BusinessReport.model_validate(row) for row in rows],
        )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/reports")
async def create_report(
    request: Request, ctx: WeeklyReader, body: GenerateReport
) -> ApiResult[BusinessReport]:
    require_manager(ctx)
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        key = uuid5(ctx.user_id, f"{ctx.project_id}/{body.request_id}")
        data = await generate(uow.session, body.kind, body.end, key)
        await _write_report_audit(
            uow.session,
            ctx=ctx,
            action="report.generate",
            resource_id=data.id,
            request_id=request.state.request_id,
            meta={"kind": body.kind, "end": body.end.isoformat(), "version": data.version},
        )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.put("/reports/schedule/{kind}")
async def schedule_report(
    request: Request, ctx: WeeklyReader, kind: Kind, enabled: bool
) -> ApiResult[bool]:
    require_manager(ctx)
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        await uow.session.execute(
            text("""
            INSERT INTO public.report_schedules(tenant_id,project_id,kind,owner_id,next_run)
            VALUES (:tid,:pid,:kind,:uid,:run)
            ON CONFLICT(tenant_id,project_id,kind) DO UPDATE SET
                owner_id=excluded.owner_id,next_run=excluded.next_run
        """),
            {
                "tid": ctx.tenant_id,
                "pid": ctx.project_id,
                "kind": kind,
                "uid": ctx.user_id,
                "run": next_run(kind, datetime.now(BEIJING).date()) if enabled else None,
            },
        )
        assert ctx.project_id is not None
        await _write_report_audit(
            uow.session,
            ctx=ctx,
            action="report.schedule",
            resource_id=ctx.project_id,
            request_id=request.state.request_id,
            meta={"kind": kind, "enabled": enabled},
        )
    return ApiResult(data=enabled, request_id=request.state.request_id)


@router.post("/reports/{report_id}/{action}")
async def approve_report(
    request: Request, ctx: WeeklyReader, report_id: UUID, action: Literal["review", "publish"]
) -> ApiResult[BusinessReport]:
    require_manager(ctx)
    query = (
        """UPDATE public.business_reports SET reviewer=:uid,reviewed_at=now()
        WHERE id=:id AND reviewer IS NULL RETURNING *"""
        if action == "review"
        else """
        UPDATE public.business_reports SET publisher=:uid,published_at=now()
        WHERE id=:id AND reviewer IS NOT NULL AND publisher IS NULL RETURNING *"""
    )
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        row = (
            (await uow.session.execute(text(query), {"uid": ctx.user_id, "id": report_id}))
            .mappings()
            .first()
        )
        if not row:
            raise AppError(
                status_code=409, code="REPORT_STATE", message="请先审核该版本或刷新报告状态。"
            )
        data = BusinessReport.model_validate(row)
        await _write_report_audit(
            uow.session,
            ctx=ctx,
            action=f"report.{action}",
            resource_id=report_id,
            request_id=request.state.request_id,
            meta={"kind": data.kind, "version": data.version},
        )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/reports/{report_id}/export/{fmt}")
async def export_report(
    request: Request, ctx: WeeklyReader, report_id: UUID, fmt: Format
) -> Response:
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        row = (
            (
                await uow.session.execute(
                    text(_VISIBLE + " AND id=:id"),
                    {"manager": is_report_manager(ctx), "id": report_id},
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="报告不可用。")
        data = BusinessReport.model_validate(row)
    return download(data, fmt)


@router.get("/insights")
async def business_insights(request: Request, ctx: WeeklyReader) -> ApiResult[Insights]:
    async with _decision_scope(request, ctx) as uow:
        await uow.session.execute(text("SET TRANSACTION READ ONLY"))
        await uow.session.execute(text("SET LOCAL statement_timeout = '8000ms'"))
        data = await report(uow.session)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/insights/decisions")
async def record_decision(
    request: Request, ctx: WeeklyReader, body: Feedback
) -> ApiResult[InsightDecision]:
    async with _decision_scope(request, ctx) as uow:
        data = await record(uow.session, ctx, body)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/insights/decisions/{metric}/{day}/review")
async def review_decision(
    request: Request, ctx: WeeklyReader, metric: Metric, day: date
) -> ApiResult[InsightDecision]:
    async with _decision_scope(request, ctx) as uow:
        data = await review(uow.session, metric, day)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/dashboard")
async def get_dashboard(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
    start: date | None = None,
    end: date | None = None,
) -> ApiResult[Dashboard]:
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        await uow.session.execute(text("SET TRANSACTION READ ONLY"))
        await uow.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        data = await dashboard(uow.session, ctx.permissions, start, end)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/auction-weekly", response_model=ApiResult[AuctionWeeklyComparison])
async def auction_weekly_comparison(
    request: Request, ctx: WeeklyReader, dimension: WeeklyDimension = "region",
    week_end: date | None = None,
) -> ApiResult[AuctionWeeklyComparison]:
    weeks = closed_weeks(week_end)
    async with _weekly_scope(request, ctx, analytics=False) as uow:
        coverage = await get_coverage(uow.session, datetime.now(BEIJING))
    async with _weekly_scope(request, ctx, analytics=True) as uow:
        await uow.session.execute(text("SET TRANSACTION READ ONLY"))
        await uow.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        data = await compare_auction_weeks(uow.session, weeks=weeks, dimension=dimension,
                                           batch=coverage.batch)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/auction-weekly/deals", response_model=ApiResult[AuctionWeeklyDeals])
async def auction_weekly_deals(
    request: Request, ctx: WeeklyReader, period: WeeklyPeriod = "current",
    week_end: date | None = None,
    region: Annotated[str | None, Query(max_length=64)] = None,
    brand: Annotated[str | None, Query(max_length=64)] = None,
    model_name: Annotated[str | None, Query(max_length=120)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[AuctionWeeklyDeals]:
    if (brand is None) != (model_name is None):
        raise AppError(status_code=422, code="INVALID_INPUT",
                       message="Brand and model must be selected together")
    weeks = closed_weeks(week_end)
    week = weeks.current if period == "current" else weeks.previous
    async with _weekly_scope(request, ctx, analytics=True) as uow:
        await uow.session.execute(text("SET TRANSACTION READ ONLY"))
        await uow.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        data = await list_auction_week_deals(uow.session, week=week, region=region, brand=brand,
                                            model_name=model_name, offset=offset, limit=limit)
    return ApiResult(data=data, request_id=request.state.request_id)


def get_text2sql_service(request: Request) -> Text2SqlService:
    """Resolve or initialize Text2SqlService from app state."""
    service: Text2SqlService | None = getattr(request.app.state, "text2sql_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        analytics_engine = getattr(request.app.state, "analytics_db_engine", None)
        if analytics_engine is None:
            analytics_engine = create_engine(request.app.state.settings.analytics_database_url)
            request.app.state.analytics_db_engine = analytics_engine
        analytics_factory = create_session_factory(analytics_engine)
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
        service = Text2SqlService(
            session_factory=session_factory,
            access_service=access_service,
            gateway=gateway,
            analytics_session_factory=analytics_factory,
        )
        request.app.state.text2sql_service = service
    return service


@router.get(
    "/views",
    response_model=ApiResult[AnalyticsCatalogData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_analytics_views(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[Text2SqlService, Depends(get_text2sql_service)],
) -> ApiResult[AnalyticsCatalogData]:
    """List whitelisted read-only analytics views and starter business queries."""
    _ = ctx
    request_id = getattr(request.state, "request_id", "-")
    return ApiResult(data=service.list_views(), request_id=request_id)


@router.get(
    "/overview",
    response_model=ApiResult[AnalyticsOverviewData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_analytics_overview(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[Text2SqlService, Depends(get_text2sql_service)],
) -> ApiResult[AnalyticsOverviewData]:
    """Return fixed read-only business KPI overview within current project RLS scope."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    data = await service.get_overview(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    )
    return ApiResult(data=data, request_id=request_id)


@router.post(
    "/text2sql",
    response_model=ApiResult[Text2SqlResult],
    responses={
        400: {"model": ApiError},
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        422: {"model": ApiError},
    },
)
async def run_text2sql(
    request: Request,
    body: Text2SqlRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[Text2SqlService, Depends(get_text2sql_service)],
) -> ApiResult[Text2SqlResult]:
    """Translate natural language business question to read-only SQL and execute under RLS."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    result = await service.query_text2sql(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=result, request_id=request_id)
