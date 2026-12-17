"""Project report snapshots, using the dashboard's source rows."""

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.access.permissions import PROJECT_ROLE_PERMISSIONS
from app.analytics.dashboard import Dashboard, dashboard
from app.analytics.disposition import BEIJING
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.logging import get_logger

Kind = Literal["daily", "weekly", "monthly", "stock", "ev", "service", "claims", "delivery", "ai"]
TITLES = {
    "daily": "经营日报",
    "weekly": "经营周报",
    "monthly": "经营月报",
    "stock": "库存专题",
    "ev": "新能源专题",
    "service": "售后专题",
    "claims": "质保专题",
    "delivery": "交割专题",
    "ai": "AI 成本专题",
}
DAY = timedelta(days=1)
logger = get_logger(__name__)


class GenerateReport(BaseModel):
    kind: Kind
    end: date
    request_id: UUID


class ReportMetric(BaseModel):
    name: str
    unit: str
    value: Decimal | None
    previous: Decimal | None


class ReportContent(BaseModel):
    title: str
    start: date
    previous_start: date
    summary: str
    metrics: list[ReportMetric]
    analysis: list[str]
    risks: list[str]
    actions: list[str]
    sources: list[str]


class BusinessReport(BaseModel):
    id: UUID
    kind: Kind
    period_end: date
    version: int
    generated_at: datetime
    scheduled: bool
    author: UUID
    reviewed_at: datetime | None
    reviewer: UUID | None
    published_at: datetime | None
    publisher: UUID | None
    content: ReportContent


class ReportLibrary(BaseModel):
    manager: bool
    schedules: dict[str, date]
    reports: list[BusinessReport]


def next_run(kind: Kind, day: date) -> date:
    if kind == "weekly":
        return day + timedelta(days=7 - day.weekday())
    if kind == "monthly":
        return (day.replace(day=1) + 32 * DAY).replace(day=1)
    return day + DAY


def period(kind: Kind, end: date) -> tuple[date, date]:
    if end.year < 1902 or end >= datetime.now(BEIJING).date() or next_run(kind, end) != end + DAY:
        raise AppError(
            status_code=422,
            code="INVALID_PERIOD",
            message="请选择已结束的周期，周报截至周日，月报截至月末。",
        )
    if kind == "monthly":
        start = end.replace(day=1)
        return start, (start - DAY).replace(day=1)
    length = {"daily": 1, "weekly": 7}.get(kind, 30)
    start = end - (length - 1) * DAY
    return start, start - length * DAY


def measures(kind: Kind, board: Dashboard) -> dict[str, tuple[str, Decimal | None]]:
    result: dict[str, tuple[str, Decimal | None]] = {}

    def add(name: str, unit: str, value: int | Decimal | None) -> None:
        result[name] = (unit, Decimal(value) if value is not None else None)

    general = kind in ("daily", "weekly", "monthly")
    sales = [
        r for r in board.sales or [] if r.day and board.current.start <= r.day <= board.current.end
    ]
    won = [r for r in sales if r.status == "completed"]
    if general:
        add("拍卖结果", "单", len(sales))
        add("成交量", "台", len(won))
        add("成交率", "%", round(Decimal(100 * len(won)) / len(sales), 2) if sales else None)
        add("成交金额", "元", sum((r.amount or 0) for r in won))
    stock = board.stock or []
    if general or kind == "stock":
        add("在库及在拍", "台", len(stock))
        add("库龄满60天", "台", sum((r.age or 0) >= 60 for r in stock))
    if general or kind == "ev":
        ev = [r for r in stock if r.category != "ice"]
        add("新能源库存", "台", len(ev))
        add("SOH低于85%", "台", sum(r.soh is not None and r.soh < 85 for r in ev))
        add("SOH缺失", "台", sum(r.soh is None for r in ev))
    if general or kind == "service":
        orders = board.orders or []
        add("新增工单", "单", len(orders))
        add("尚未关单", "单", sum(r.status != "closed" for r in orders))
    if general or kind == "claims":
        claims = board.claims or []
        add("理赔申请", "单", len(claims))
        add("理赔申请额", "元", sum((r.amount or 0) for r in claims))
    if kind == "delivery":
        add("成交车辆", "台", len(won))
        for status in ("已交割", "逾期", "待登记", "办理中"):
            add(status, "台", sum(r.delivery == status for r in won))
    if kind == "ai":
        usage = board.usage or []
        add("模型调用", "次", sum(r.calls or 0 for r in usage))
        add("结算Token", "个", sum(r.tokens or 0 for r in usage))
        add("结算成本", "元", sum((r.amount or 0) for r in usage))
    return result


async def compose(session: AsyncSession, kind: Kind, end: date) -> ReportContent:
    start, prev = period(kind, end)
    perms = PROJECT_ROLE_PERMISSIONS["project_admin" if kind in ("delivery", "ai") else "analyst"]
    current = await dashboard(session, perms, start, end)
    now = measures(kind, current)
    prior = None if kind in ("stock", "ev") else await dashboard(session, perms, prev, start - DAY)
    old = measures(kind, prior) if prior else {}
    metrics = []
    risks = []
    actions = []
    sources = []
    analysis = []
    for name, (unit, value) in now.items():
        before = (
            old[name][1]
            if name in old
            and name not in ("在库及在拍", "库龄满60天", "新能源库存", "SOH低于85%", "SOH缺失")
            else None
        )
        metrics.append(ReportMetric(name=name, unit=unit, value=value, previous=before))
    if "成交率" in now or kind == "delivery":
        sources.append("拍卖结果按成交业务日归集，成交率分母含流拍和取消。")
        if not current.current.confirmed or not prior or not prior.current.confirmed:
            risks.append("拍卖覆盖未完整确认，数字仅反映已录入记录。")
            actions.append("核对两期拍卖批次后再判断变化。")
    if "新能源库存" in now or kind == "stock":
        sources.append(
            f"库存为生成时在库及在拍车辆，确认批次日期 {current.snapshot or '未知'}。"
            "新能源按非燃油车统计，不做历史环比。"
        )
        if current.snapshot != current.as_of.date():
            risks.append("当日库存尚未确认。")
            actions.append("核实库存同步时间。")
    if "新增工单" in now:
        sources.append("售后工单按北京时间创建日统计，关单状态取生成时。")
    if "理赔申请" in now:
        sources.append("质保按报案日汇总申请额，含拒赔，非实付。")
    if kind == "delivery":
        sources.append("仅统计期内成交车辆，交割状态取生成时。")
    if kind == "ai":
        sources.append("本业务线模型调用按预算日汇总结算成本，不含其他项目。")
    checks = {
        "库龄满60天": "逐车检查流拍记录与定价。",
        "SOH低于85%": "复测电池健康度。",
        "SOH缺失": "补录电池检测结果。",
        "尚未关单": "联系工单负责人确认进度。",
        "逾期": "复核交割期限并联系经办人。",
        "待登记": "补录交割日期。",
    }
    for m in metrics:
        if m.name in checks and m.value:
            risks.append(f"{m.name} {m.value}{m.unit}")
            actions.append(checks[m.name])
        if m.value is None:
            analysis.append(f"{m.name}缺少有效分母。")
        elif m.previous is None:
            analysis.append(f"{m.name} {m.value}{m.unit}，无可比基数。")
        else:
            delta = m.value - m.previous
            analysis.append(
                f"{m.name}较上期 {delta:+f}{' 个百分点' if m.unit == '%' else m.unit}。"
            )
            if delta > 0 and m.name in ("结算成本", "理赔申请额"):
                risks.append(f"{m.name}上升，需核对构成。")
                actions.append("对照明细检查单笔金额和业务量。")
    summary = (
        f"{metrics[0].name} {metrics[0].value}{metrics[0].unit}，"
        if metrics
        else ""
    ) + f"共 {len(metrics)} 项指标，{len(risks)} 项待核实。"
    return ReportContent(
        title=TITLES[kind],
        start=start,
        previous_start=prev,
        summary=summary,
        metrics=metrics,
        analysis=analysis,
        risks=risks or ["已录入数据未触发本报告规则。"],
        actions=actions or ["核对来源完整性，跟踪下一期变化。"],
        sources=sources,
    )


async def generate(
    session: AsyncSession, kind: Kind, end: date, request_id: UUID, scheduled: bool = False
) -> BusinessReport:
    params = {"kind": kind, "end": end, "id": request_id, "scheduled": scheduled}
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended(current_setting('app.project_id', true), 0))"
        )
    )
    existing = (
        (await session.execute(text("SELECT * FROM public.business_reports WHERE id=:id"), params))
        .mappings()
        .first()
    )
    if existing:
        if (
            existing["kind"] != kind
            or existing["period_end"] != end
            or existing["scheduled"] != scheduled
        ):
            raise AppError(
                status_code=409, code="REPORT_CONFLICT", message="生成请求已用于其他报告。"
            )
        return BusinessReport.model_validate(existing)
    content = await compose(session, kind, end)
    row = (
        (
            await session.execute(
                text("""
        INSERT INTO public.business_reports
            (tenant_id,project_id,id,kind,period_end,version,author,scheduled,content)
        SELECT current_setting('app.tenant_id')::uuid,current_setting('app.project_id')::uuid,
            :id,:kind,:end,coalesce(max(version),0)+1,current_setting('app.user_id')::uuid,
            :scheduled,CAST(:body AS jsonb)
        FROM public.business_reports WHERE kind=:kind AND period_end=:end RETURNING *
    """),
                {**params, "body": content.model_dump_json()},
            )
        )
        .mappings()
        .one()
    )
    return BusinessReport.model_validate(row)


async def run_due(engine: AsyncEngine, worker_engine: AsyncEngine | None = None) -> None:
    factory = create_session_factory(engine)
    worker_factory = create_session_factory(worker_engine or engine)
    async with worker_factory() as db:
        jobs = (await db.execute(text("SELECT * FROM public.due_business_reports()"))).all()
    for job in jobs:
        try:
            async with ScopedUnitOfWork(
                factory, user_id=job.owner_id, tenant_id=job.tenant_id, project_id=job.project_id
            ) as uow:
                changed = await uow.session.scalar(
                    text("""
                    UPDATE public.report_schedules SET next_run=:following
                    WHERE kind=:kind AND next_run=:day AND owner_id=:owner RETURNING kind
                """),
                    {
                        "following": next_run(job.kind, job.next_run),
                        "day": job.next_run,
                        "kind": job.kind,
                        "owner": job.owner_id,
                    },
                )
                if changed:
                    key = uuid5(
                        NAMESPACE_URL, f"automind/{job.project_id}/{job.kind}/{job.next_run}"
                    )
                    await generate(uow.session, job.kind, job.next_run - DAY, key, True)
        except Exception:
            logger.exception("report_generation_failed", project=str(job.project_id), kind=job.kind)


async def report_loop(engine: AsyncEngine, worker_engine: AsyncEngine | None = None) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await run_due(engine, worker_engine)
        except Exception:
            logger.exception("report_scheduler_failed")
