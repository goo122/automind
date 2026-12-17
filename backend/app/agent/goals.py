"""Project goals with scheduled, evidence-based checkpoints."""

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.access.service import VerifiedContext
from app.analytics.disposition import BEIJING, get_coverage
from app.analytics.insights import MIN_SAMPLE, WINDOW
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.logging import get_logger

logger = get_logger(__name__)


METRICS = {
    "inventory": ("goal", "库存", "库存运营", "复核流拍、同类成交与定价制度"),
    "rate": ("rate_goal", "成交率", "经营分析", "核对流拍原因和车源结构，联查积压库存"),
    "delivery": ("delivery_goal", "交割准时率", "交割运营", "优先处理临期交割，核对逾期原因"),
    "claim": ("claim_goal", "理赔待补件", "质保审核", "核实缺少的材料并跟进补件"),
}


class GoalInput(BaseModel):
    metric: Literal["inventory", "rate", "delivery", "claim"] = "inventory"
    days: int = Field(ge=7, le=90)
    percent: int = Field(ge=1, le=100)


class Checkpoint(BaseModel):
    day: date
    batch: str
    actual: int
    expected: int
    advice: str


class InventoryGoal(GoalInput):
    id: UUID
    status: Literal["waiting", "tracking", "behind", "achieved", "missed", "canceled"] = "waiting"
    baseline: int | None = None
    target: int | None = None
    end: date | None = None
    due: date
    checked: datetime | None = None
    gap: str = ""
    history: list[Checkpoint] = Field(default_factory=list)


def measure(goal: InventoryGoal, day: date, count: int, batch: str) -> None:
    rate = goal.metric in ("rate", "delivery")
    unit = "个百分点" if rate else "单" if goal.metric == "claim" else "辆"
    action = METRICS[goal.metric][3]
    if goal.baseline is None:
        if not rate and not count:
            goal.gap = "当前积压为零，无可压降基数。请核对目标或取消。"
            return
        goal.baseline = count
        goal.target = goal.percent if rate else count * (100 - goal.percent) // 100
        goal.end = day + timedelta(days=goal.days)
    assert goal.target is not None and goal.end is not None
    elapsed = goal.days - (goal.end - day).days
    expected = goal.baseline - (goal.baseline - goal.target) * elapsed // goal.days
    if rate:
        expected = min(
            goal.target, goal.baseline + (goal.target - goal.baseline) * elapsed // goal.days
        )
    diff = expected - count if rate else count - expected
    goal.gap = ""
    if day == goal.end:
        goal.status = "missed" if diff > 0 else "achieved"
        advice = (
            f"到期差距 {diff} {unit}，请{action}。" if diff > 0 else "到期达标，请复核执行效果。"
        )
    elif diff > 0:
        goal.status = "behind"
        advice = f"落后 {diff} {unit}，请{action}，改为 3 天复查。"
    else:
        goal.status = "tracking"
        advice = (
            "已达到目标值，持续跟踪至到期。"
            if (count >= goal.target if rate else count <= goal.target)
            else f"按周跟踪，请{action}。"
        )
    goal.history.append(
        Checkpoint(day=day, batch=batch, actual=count, expected=expected, advice=advice)
    )
    goal.due = min(goal.end, day + timedelta(days=3 if diff > 0 else 7))


async def evaluate_service(db: AsyncSession, goal: InventoryGoal, day: date, now: datetime) -> None:
    if goal.metric == "claim":
        if day != now.date():
            goal.gap = "无法用当前补件状态还原到期日，请人工复盘后停止目标。"
            return
        total, pending = (
            await db.execute(
                text("""
            SELECT count(*), count(*) FILTER (WHERE w.status='open' AND (
                SELECT to_stage FROM public.claim_reviews WHERE claim_id=w.id
                ORDER BY revision DESC LIMIT 1
            )='pending_materials')
            FROM public.analytics_warranty_claims w
        """)
            )
        ).one()
        if not total:
            goal.gap = "暂无理赔记录，请核对售后数据。"
            return
        measure(goal, day, pending, f"理赔台账 · 共 {total} 单")
        return

    start = day - WINDOW
    params = {"start": start, "day": day}
    if goal.metric == "rate":
        batch = (await get_coverage(db, now)).batch
        if not batch or batch.deals_from > start or batch.deals_through < day - timedelta(days=1):
            goal.gap = f"缺少覆盖 {start} 至 {day - timedelta(days=1)} 的拍卖批次。"
            return
        source = batch.batch_ref
        query = """
            SELECT count(*),count(*) FILTER (WHERE deal_status='completed')
            FROM public.analytics_auction_deals WHERE deal_date>=:start AND deal_date<:day
        """
    else:
        source = "交割台账"
        query = """
            SELECT count(*),count(*) FILTER (
                WHERE (r.finished_at AT TIME ZONE 'Asia/Shanghai')::date <= r.due_date
            )
            FROM public.delivery_records r JOIN public.analytics_auction_deals d ON d.id=r.deal_id
            WHERE d.deal_status='completed' AND r.due_date>=:start AND r.due_date<:day
        """
    total, success = (await db.execute(text(query), params)).one()
    if total < MIN_SAMPLE:
        goal.gap = f"{source}近 {WINDOW.days} 个完整自然日仅 {total} 单，至少需要 {MIN_SAMPLE} 单。"
        return
    measure(goal, day, success * 100 // total, f"{source} · {success}/{total}")


async def evaluate(db: AsyncSession, goal: InventoryGoal, now: datetime) -> None:
    today = now.date()
    if today < goal.due:
        return
    goal.checked = now
    day = min(today, goal.end or today)
    if goal.metric != "inventory":
        await evaluate_service(db, goal, day, now)
        return
    row = (
        await db.execute(
            text("""
        SELECT aged,batch_ref FROM public.inventory_counts
        WHERE day=:day ORDER BY synced_at DESC,batch_ref DESC LIMIT 1
    """),
            dict(day=day),
        )
    ).first()
    if day == today:
        coverage = await get_coverage(db, now)
        if (
            not coverage.inventory_current
            or not coverage.batch
            or not row
            or coverage.batch.batch_ref != row.batch_ref
        ):
            row = None
    if not row or row.aged is None:
        goal.gap = f"缺少 {day} 的有效库龄快照，请在库存处置中核对批次。"
        return
    measure(goal, day, row.aged, row.batch_ref)


def next_run(goal: InventoryGoal, now: datetime) -> datetime | None:
    if goal.status in ("achieved", "missed", "canceled"):
        return None
    if goal.gap:
        return now + timedelta(hours=1)
    return datetime.combine(goal.due, time.min, BEIJING)


async def create(db: AsyncSession, ctx: VerifiedContext, body: GoalInput) -> InventoryGoal:
    now = datetime.now(BEIJING)
    goal = InventoryGoal(id=uuid4(), due=now.date(), **body.model_dump())
    await evaluate(db, goal, now)
    created = await db.scalar(
        text("""
        INSERT INTO public.inventory_goals(id,tenant_id,project_id,owner_id,next_run,data)
        VALUES(:id,:tid,:pid,:uid,:due,CAST(:data AS jsonb))
        ON CONFLICT DO NOTHING RETURNING id
    """),
        dict(
            id=goal.id,
            tid=ctx.tenant_id,
            pid=ctx.project_id,
            uid=ctx.user_id,
            due=next_run(goal, now),
            data=goal.model_dump_json(),
        ),
    )
    if not created:
        raise AppError(
            status_code=409, code="GOAL_ACTIVE", message="同一指标已有执行中的目标，请刷新。"
        )
    return goal


async def advance(
    db: AsyncSession, goal_id: UUID, *, cancel: bool = False, scheduled: bool = False
) -> InventoryGoal | None:
    raw = await db.scalar(
        text("""
        SELECT data FROM public.inventory_goals WHERE id=:id AND next_run IS NOT NULL
          AND (NOT :scheduled OR next_run<=now()) FOR UPDATE
    """),
        dict(id=goal_id, scheduled=scheduled),
    )
    if not raw:
        if scheduled:
            return None
        raise AppError(status_code=409, code="GOAL_CHANGED", message="目标已结束或不可见，请刷新。")
    goal = InventoryGoal.model_validate(raw)
    now = datetime.now(BEIJING)
    if cancel:
        goal.status = "canceled"
        goal.gap = ""
    else:
        await evaluate(db, goal, now)
    await db.execute(
        text("""
        UPDATE public.inventory_goals SET data=CAST(:data AS jsonb),next_run=:due WHERE id=:id
    """),
        dict(data=goal.model_dump_json(), due=next_run(goal, now), id=goal_id),
    )
    return goal


async def run_due(engine: AsyncEngine, worker: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with create_session_factory(worker)() as db:
        jobs = (await db.execute(text("SELECT * FROM public.due_inventory_goals()"))).all()
    for job in jobs:
        try:
            async with ScopedUnitOfWork(
                factory, user_id=job.owner_id, tenant_id=job.tenant_id, project_id=job.project_id
            ) as uow:
                await advance(uow.session, job.id, scheduled=True)
        except Exception:
            logger.exception("goal_check_failed", goal=str(job.id))


async def goal_loop(engine: AsyncEngine, worker: AsyncEngine) -> None:
    while True:
        try:
            await run_due(engine, worker)
        except Exception:
            logger.exception("goal_scheduler_failed")
        await asyncio.sleep(60)
