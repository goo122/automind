"""Project task inbox. Each scan reads authoritative sources under current permissions."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import permissions as perm
from app.access.service import VerifiedContext
from app.agent.dispatch import GOAL_RULES, DispatchAction, dispatch
from app.agent.experience import METHODS, Memory, recall, topic
from app.agent.goals import METRICS, InventoryGoal
from app.analytics.disposition import BEIJING, get_coverage
from app.analytics.insights import MIN_SAMPLE, WINDOW
from app.core.errors import AppError

Stage = Literal["open", "due", "overdue", "verify", "done"]


class Task(BaseModel):
    key: str
    title: str
    reference: str
    owner: str
    reason: str
    stage: Stage = "open"
    due: datetime | None = None
    high: bool = False
    submitted: bool = False
    approve: bool = False
    actionable: bool = True
    link: str = ""
    triggers: list[str] = Field(default_factory=list)
    assignment: str = ""
    assignment_version: int = 0
    mine: bool = False
    can_review: bool = False
    deadline: datetime | None = None
    priority: int = 0
    level: int = 0


class Event(BaseModel):
    at: datetime
    note: str


class InboxItem(Task):
    events: list[Event]
    seen: bool
    revision: int


class RoleStats(BaseModel):
    role: str
    pending: int
    overdue: int
    completed: int
    on_time: int
    hours: float | None
    score: float | None
    ratings: int


class ReviewItem(BaseModel):
    methods: dict[str, str] = Field(default_factory=dict)
    key: str
    version: int
    label: str
    name: str
    finished: datetime


class Inbox(BaseModel):
    goals: list[InventoryGoal] = Field(default_factory=list)
    memory: Memory | None = None
    scanned_at: datetime
    items: list[InboxItem]
    unread: int
    stats: list[RoleStats] = Field(default_factory=list)
    reviews: list[ReviewItem] = Field(default_factory=list)


class Receipt(BaseModel):
    key: str
    revision: int


def deadline(now: datetime, due: datetime, window: timedelta) -> Stage:
    if due <= now:
        return "overdue"
    return "due" if due - now < window else "open"


def eligible(ctx: VerifiedContext) -> set[str]:
    policies = {
        "vehicle": perm.PERM_PROJECT_DISPOSITION_READ,
        "delivery": perm.PERM_PROJECT_DELIVERY,
        "order": perm.PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
        "claim": perm.PERM_PROJECT_CLAIM_REVIEW,
        "policy": perm.PERM_PROJECT_KB_MANAGE,
        "budget": perm.PERM_TENANT_AUDIT_READ,
    }
    kinds = {k for k, p in policies.items() if p in ctx.permissions}
    kinds.update(k for k, (_, permission) in GOAL_RULES.items() if permission in ctx.permissions)
    if {
        perm.PERM_PROJECT_QA_QUERY,
        perm.PERM_PROJECT_DISPOSITION_READ,
        perm.PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    } <= ctx.permissions:
        kinds.add("patrol")
    if "order" in kinds or perm.PERM_PROJECT_QA_QUERY in ctx.permissions:
        kinds.add("approval")
    return kinds


def trend_task(
    metric: str, before: Decimal, current: Decimal, n: int, m: int, covered: bool, window: str
) -> Task | None:
    sales = metric == "rate"
    name = "成交率" if sales else "理赔金额"
    gap = ""
    if not covered:
        gap = "请补核两期拍卖成交覆盖"
    elif min(n, m) < MIN_SAMPLE:
        gap = f"每期至少需要 {MIN_SAMPLE} 单，请核对数据完整性"
    elif not sales and before <= 0:
        gap = "前期金额无有效基数，请核对理赔明细"
    elif (sales and before - current < 5) or (not sales and current < before * Decimal("1.2")):
        return None
    if gap:
        reason = gap
    elif sales:
        reason = f"{before:.2f}% → {current:.2f}%，下降 {before - current:.2f} 个百分点。"
        reason += "核对车源结构、取消原因与保留价"
    else:
        reason = f"{before:.2f} → {current:.2f} 元，上升 {(current / before - 1):.1%}。"
        reason += "核对大额个案、报案量和集中补录"
    return Task(
        key=f"patrol:{metric}",
        title=name + ("待核实" if gap else "下降" if sales else "上升"),
        reference="连续两个完整 30 天",
        owner="运营负责人" if sales else "理赔负责人",
        reason=f"{window} · 前期 {n} 单，本期 {m} 单 · {reason}",
        triggers=[gap or metric],
        stage="verify" if gap else "open",
        high=not gap,
        link=metric,
    )


async def collect(
    session: AsyncSession, ctx: VerifiedContext, now: datetime, kinds: set[str]
) -> dict[str, Task | None]:
    # A present key with no warning is different from a missing source.
    results: dict[str, Task | None] = {}
    if "vehicle" in kinds or "patrol" in kinds:
        coverage = await get_coverage(session, now)
    if "patrol" in kinds:
        today = now.astimezone(BEIJING).date()
        start = today - 2 * WINDOW
        batch = coverage.batch
        covered = bool(
            batch and batch.deals_from <= start and batch.deals_through >= today - timedelta(days=1)
        )
        rows = await session.execute(
            text("""
            SELECT 'rate' AS metric, deal_date >= :mid AS recent, count(*) AS samples,
                   round(100 * avg((deal_status='completed')::int), 2) AS amount
            FROM public.analytics_auction_deals WHERE deal_date >= :start AND deal_date < :today
            GROUP BY 2
            UNION ALL
            SELECT 'claims', reported_at >= :mid, count(*), sum(claim_amount_yuan)
            FROM public.analytics_warranty_claims
            WHERE reported_at >= :start AND reported_at < :today
            GROUP BY 2
        """),
            {"start": start, "mid": today - WINDOW, "today": today},
        )
        values = {(r.metric, r.recent): (r.amount or Decimal(0), r.samples) for r in rows}
        for metric in ("rate", "claims"):
            before, n = values.get((metric, False), (Decimal(0), 0))
            current, m = values.get((metric, True), (Decimal(0), 0))
            results[f"patrol:{metric}"] = trend_task(
                metric,
                before,
                current,
                n,
                m,
                metric == "claims" or covered,
                f"{start} 至 {today - timedelta(days=1)}",
            )
    if "vehicle" in kinds:
        vehicles = await session.execute(
            text("""
            WITH ranked AS (
                SELECT upper(vin) AS vin, deal_status,
                       row_number() OVER (PARTITION BY upper(vin)
                                          ORDER BY deal_date DESC, deal_no DESC) AS seq
                FROM public.analytics_auction_deals
                WHERE deal_date BETWEEN :start AND :today
            ), streak AS (
                SELECT vin FROM ranked WHERE seq <= 2 GROUP BY vin
                HAVING count(*) = 2 AND bool_and(deal_status='unsold')
            )
            SELECT v.id,v.vin,v.inventory_days,v.fuel_type,v.battery_soh,v.status,
                   s.vin IS NOT NULL AS repeated
            FROM public.analytics_vehicle_inventory v LEFT JOIN streak s ON s.vin=upper(v.vin)
            ORDER BY v.updated_at DESC LIMIT 500
        """),
            {"start": coverage.window_start, "today": coverage.business_date},
        )
        for v in vehicles:
            key = f"vehicle:{v.id}"
            results[key] = None
            if v.status not in ("in_stock", "in_auction"):
                continue
            reasons = []
            triggers = []
            if v.inventory_days >= 30:
                reasons.append(f"库龄 {v.inventory_days} 天")
                triggers.append("age")
            if v.repeated:
                reasons.append("近 90 天最近两次均流拍")
                triggers.append("unsold")
            low = v.fuel_type in ("ev", "phev") and v.battery_soh is not None and v.battery_soh < 85
            if low:
                reasons.append(f"电池 SOH {v.battery_soh}%")
                triggers.append("soh")
            if reasons:
                verify = not coverage.inventory_current or (
                    v.repeated and not coverage.deals_complete
                )
                if verify:
                    reasons.append("数据批次待确认")
                results[key] = Task(
                    key=key,
                    title="库存与车况",
                    triggers=triggers,
                    reference=v.vin,
                    owner="运营、查定人员" if low else "运营人员",
                    reason=" · ".join(reasons),
                    high=low or v.repeated,
                    stage="verify" if verify else "open",
                    link=v.vin,
                )

    if "delivery" in kinds:
        deliveries = await session.execute(
            text("""
            SELECT d.id,d.deal_no,d.deal_status,r.owner_id,r.owner_name,r.due_date,r.finished_at
            FROM public.analytics_auction_deals d
            LEFT JOIN public.delivery_records r ON d.id=r.deal_id
            ORDER BY d.deal_date DESC LIMIT 500
        """)
        )
        for d in deliveries:
            key = f"delivery:{d.id}"
            results[key] = None
            if d.deal_status != "completed" or d.finished_at:
                continue
            due = (
                datetime.combine(d.due_date + timedelta(days=1), time.min, BEIJING)
                if d.due_date
                else None
            )
            stage = deadline(now, due, timedelta(days=1)) if due else "verify"
            if stage == "open":
                continue
            results[key] = Task(
                key=key,
                title="交割跟进",
                reference=d.deal_no,
                link=d.deal_no,
                owner=d.owner_name or "交割专员",
                stage=stage,
                due=due,
                high=stage == "overdue",
                actionable=d.owner_id in (None, ctx.user_id)
                or perm.PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions,
                reason=f"交割截止日 {d.due_date}" if due else "截止日尚未登记，需核实",
            )

    if "order" in kinds:
        orders = await session.execute(
            text("""
            SELECT id,order_no,created_at,status FROM public.after_sales_work_orders
            ORDER BY created_at DESC LIMIT 500
        """)
        )
        for order in orders:
            key = f"order:{order.id}"
            due = order.created_at + timedelta(hours=48)
            results[key] = None
            if order.status != "closed" and now > due:
                results[key] = Task(
                    key=key,
                    title="售后工单积压",
                    reference=order.order_no,
                    owner="售后人员",
                    reason="创建超过 48 小时仍未关闭",
                    stage="overdue",
                    high=True,
                    due=due,
                    link=order.order_no,
                )

    if "claim" in kinds:
        claims = await session.execute(
            text("""
            SELECT w.id,w.claim_no,w.status,r.to_stage AS stage
            FROM public.analytics_warranty_claims w
            LEFT JOIN LATERAL (
                SELECT to_stage FROM public.claim_reviews WHERE claim_id=w.id
                ORDER BY revision DESC LIMIT 1
            ) r ON true
            ORDER BY w.reported_at DESC LIMIT 500
        """)
        )
        for c in claims:
            key = f"claim:{c.id}"
            results[key] = None
            if c.status == "open" and c.stage == "pending_materials":
                results[key] = Task(
                    key=key,
                    title="理赔补件",
                    reference=c.claim_no,
                    owner="质保审核员",
                    reason="审核已退回，等待补件",
                    link=c.claim_no,
                )

    if "policy" in kinds:
        docs = await session.execute(
            text("""
            SELECT d.id,v.display_name,v.effective_to
            FROM public.documents d JOIN public.knowledge_bases k ON k.id=d.kb_id
            LEFT JOIN public.document_versions v ON v.id=d.published_version_id
                AND v.status='published' AND d.status='active' AND k.status='active'
        """)
        )
        for doc in docs:
            key = f"policy:{doc.id}"
            results[key] = None
            if doc.effective_to:
                stage = deadline(now, doc.effective_to, timedelta(days=7))
                if stage != "open":
                    results[key] = Task(
                        key=key,
                        title="制度时效",
                        reference=doc.display_name,
                        owner="资料管理员",
                        reason="已失效" if stage == "overdue" else "距失效不足 7 天",
                        high=stage == "overdue",
                        stage=stage,
                        due=doc.effective_to,
                        link=str(doc.id),
                    )

    if "approval" in kinds:
        approvals = await session.execute(
            text("""
            SELECT id,tool_name,requester_user_id,status,expires_at,arguments_json->>'vin' AS vin
            FROM public.agent_tool_approvals
        """)
        )
        for a in approvals:
            mine = a.requester_user_id == ctx.user_id
            price = a.tool_name == "adjust_vehicle_reserve_price"
            permission = (
                perm.PERM_PROJECT_AGENT_PRICE_ADJUST_APPROVE
                if price
                else perm.PERM_PROJECT_AGENT_WORK_ORDER_APPROVE
            )
            if not mine and permission not in ctx.permissions:
                continue
            if price and perm.PERM_PROJECT_AGENT_PRICE_ADJUST not in ctx.permissions:
                continue
            key = f"approval:{a.id}"
            stage = deadline(now, a.expires_at, timedelta(hours=2)) if a.expires_at else "open"
            status = a.status
            if status == "pending_approval" and stage == "overdue":
                status = "expired"
            if status != "pending_approval":
                stage = "done"
            label = {
                "pending_approval": "待审批",
                "rejected": "已驳回",
                "approved_executed": "已执行",
                "failed": "执行失败",
                "expired": "已过期",
            }[status]
            if stage == "due":
                label += "，距截止不足 2 小时"
            results[key] = Task(
                key=key,
                title="调价申请" if price else "工单申请",
                reference=f"{a.vin or ''} · {str(a.id)[:8]}",
                owner="审批人员",
                reason=label,
                stage=stage,
                due=a.expires_at,
                submitted=mine,
                approve=not mine and stage != "done",
                high=price or stage == "due",
                actionable=not mine,
                link=str(a.id) if perm.PERM_PROJECT_QA_QUERY in ctx.permissions else a.vin or "",
            )

    if "budget" in kinds:
        day = now.astimezone(UTC).date()
        budget = (
            await session.execute(
                text("""
            SELECT limit_tokens,spent_tokens,limit_cost_micro,spent_cost_micro
            FROM public.tenant_daily_budgets WHERE tenant_id=:tenant AND budget_date=:day
        """),
                {"tenant": ctx.tenant_id, "day": day},
            )
        ).one_or_none()
        if budget is None:
            results["budget:daily"] = Task(
                key="budget:daily",
                title="模型额度",
                reference=f"{day} UTC",
                owner="租户管理员",
                reason="当日额度未登记，请核实模型可用性",
                stage="verify",
                high=True,
                link="usage",
            )
        else:
            results["budget:daily"] = None
            reasons = []
            triggers = []
            for name, spent, limit in (
                ("Token", budget.spent_tokens, budget.limit_tokens),
                ("费用", budget.spent_cost_micro, budget.limit_cost_micro),
            ):
                if limit and spent * 5 >= limit * 4:
                    reasons.append(f"{name}已用 {spent * 100 // limit}%")
                    triggers.append(name)
            if reasons:
                results["budget:daily"] = Task(
                    key="budget:daily",
                    title="模型额度",
                    triggers=triggers,
                    reference=f"{day} UTC",
                    owner="租户管理员",
                    reason=" · ".join(reasons),
                    high=True,
                    link="usage",
                )
    return results


def reconcile(
    previous: dict[str, InboxItem],
    sources: dict[str, Task | None],
    kinds: set[str],
    now: datetime,
    receipt: Receipt | None = None,
    *,
    receipts: list[Receipt] | None = None,
) -> dict[str, InboxItem]:
    items: dict[str, InboxItem] = {}
    batch_map: dict[str, int] = {}
    if receipt is not None:
        batch_map[receipt.key] = receipt.revision
    for entry in receipts or ():
        batch_map[entry.key] = entry.revision
    for key in sources.keys() | previous.keys():
        if key.split(":")[0] not in kinds:
            continue
        old = previous.get(key)
        task = sources.get(key)
        if task is None:
            if not old:
                continue
            if key.startswith("approval:"):
                continue
            if old.stage == "done":
                if now - old.events[-1].at < timedelta(days=30):
                    items[key] = old
                continue
            if key not in sources:
                task = Task(
                    key=key,
                    title=old.title,
                    reference=old.reference,
                    owner=old.owner,
                    stage="verify",
                    reason="来源缺失，请核对原始记录",
                )
            else:
                task = Task(
                    key=key,
                    title=old.title,
                    reference=old.reference,
                    owner=old.owner,
                    stage="done",
                    reason="已解除，业务条件不再满足",
                    actionable=False,
                )
        events = list(old.events) if old else []
        revision = old.revision if old else 0
        seen = old.seen if old else False
        # Changing the displayed percentage or age alone must not re-notify.
        ignore = {"reason"} if task.triggers else set()
        if not old or any(getattr(old, k) != v for k, v in task.model_dump(exclude=ignore).items()):
            revision += 1
            seen = task.stage == "done"
            events.append(Event(at=now, note=f"{task.owner} · {task.reason}"))
        target_rev = batch_map.get(key)
        if target_rev is not None and revision == target_rev and not seen:
            seen = True
            events.append(Event(at=now, note="我已知悉，等待原单处理"))
        items[key] = InboxItem(
            **task.model_dump(), events=events[-20:], seen=seen, revision=revision
        )
    if receipt and (receipt.key not in items or items[receipt.key].revision != receipt.revision):
        raise AppError(status_code=409, code="TASK_CHANGED", message="待办已变化，请刷新后核对。")
    return items


async def scan(
    session: AsyncSession,
    ctx: VerifiedContext,
    receipt: Receipt | None = None,
    *,
    receipts: list[Receipt] | None = None,
    action: DispatchAction | None = None,
) -> Inbox:
    scope = {"tid": ctx.tenant_id, "pid": ctx.project_id, "uid": ctx.user_id}
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:pid AS text), 0))"),
        {"pid": str(ctx.project_id)},
    )
    await session.execute(
        text("""
        INSERT INTO public.task_inboxes(tenant_id,project_id,user_id)
        VALUES (:tid,:pid,:uid) ON CONFLICT DO NOTHING
    """),
        scope,
    )
    raw = await session.scalar(
        text("""
        SELECT items FROM public.task_inboxes
        WHERE tenant_id=:tid AND project_id=:pid AND user_id=:uid FOR UPDATE
    """),
        scope,
    )
    adapter = TypeAdapter(dict[str, InboxItem])
    previous = adapter.validate_python(raw)
    now = datetime.now(BEIJING)
    kinds = eligible(ctx)
    sources = await collect(session, ctx, now, kinds)
    goals = []
    allowed = kinds.intersection(GOAL_RULES)
    if allowed:
        rows = await session.scalars(
            text("""
            SELECT data FROM public.inventory_goals
            WHERE coalesce(data->>'metric','inventory') = ANY(CAST(:metrics AS text[]))
            ORDER BY (next_run IS NOT NULL) DESC,created_at DESC LIMIT 6
        """),
            dict(metrics=[m for m, rule in METRICS.items() if rule[0] in allowed]),
        )
        goals = [InventoryGoal.model_validate(row) for row in rows]
        for old_key in await session.scalars(
            text("""
            SELECT task_key FROM public.agent_assignments
            WHERE split_part(task_key,':',1) = ANY(CAST(:kinds AS text[])) AND state <> 'done'
        """),
            dict(kinds=list(allowed)),
        ):
            sources[old_key] = None
        for old_key in previous:
            if old_key.split(":")[0] in allowed:
                sources[old_key] = None
        for goal in goals:
            if not goal.gap and goal.status != "behind":
                continue
            kind, label, role, _ = METRICS[goal.metric]
            key = f"{kind}:{goal.id}"
            verb = "达到" if goal.metric in ("rate", "delivery") else "压降"
            sources[key] = Task(
                key=key,
                title=f"{label}目标跟进",
                reference=f"{goal.days} 天{verb} {goal.percent}%",
                owner=role,
                reason=goal.gap or goal.history[-1].advice,
                stage="verify" if goal.gap else "open",
                high=goal.status == "behind",
                due=datetime.combine(goal.end, time.max, BEIJING) if goal.end else None,
                link=str(goal.id),
            )
    await dispatch(session, ctx, sources, action, now)
    items = reconcile(previous, sources, kinds, now, receipt, receipts=receipts)
    if items != previous:
        await session.execute(
            text("""UPDATE public.task_inboxes SET items=CAST(:items AS jsonb)
                    WHERE tenant_id=:tid AND project_id=:pid AND user_id=:uid"""),
            {**scope, "items": adapter.dump_json(items).decode()},
        )
    ordered = sorted(
        items.values(),
        key=lambda t: (
            t.stage == "done",
            not t.actionable,
            -t.level,
            t.seen,
            not t.high,
            t.stage != "overdue",
            -t.events[-1].at.timestamp(),
            t.key,
        ),
    )
    result = Inbox(
        items=ordered,
        scanned_at=now,
        unread=sum(t.actionable and not t.seen for t in ordered),
        goals=goals,
    )
    if perm.PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions:
        since = now - timedelta(days=30)
        stats = await session.execute(
            text("""
            WITH active AS (
                SELECT position,count(*) pending,count(*) FILTER(WHERE deadline<=:now) overdue
                FROM public.agent_assignments WHERE state <> 'done' AND position IS NOT NULL
                GROUP BY position
            ), closed AS (
                SELECT position,count(*) completed,count(*) FILTER(WHERE finished<deadline) on_time,
                    round(avg(extract(epoch FROM finished-started))/3600,2) hours,
                    round(avg(rating),2) score,count(rating) ratings
                FROM public.agent_completions WHERE finished>=:since GROUP BY position
            )
            SELECT position AS role,coalesce(pending,0) pending,coalesce(overdue,0) overdue,
                coalesce(completed,0) completed,coalesce(on_time,0) on_time,hours,score,
                coalesce(ratings,0) ratings FROM active FULL JOIN closed USING(position)
            ORDER BY position
        """),
            dict(now=now, since=since),
        )
        result.stats = [RoleStats.model_validate(row) for row in stats.mappings()]
        reviews = await session.execute(
            text("""
            SELECT task_key AS key,revision AS version,label,finished,
                coalesce(m.name,'已离岗') AS name FROM public.agent_completions c
            LEFT JOIN public.app_dispatch_members() m ON m.uid=c.assignee
            WHERE finished>=:since AND rating IS NULL AND assignee<>:uid
            ORDER BY finished,task_key LIMIT 20
        """),
            dict(since=since, uid=ctx.user_id),
        )
        result.reviews = [
            ReviewItem.model_validate({**row, "methods": METHODS.get(topic(row["key"]), {})})
            for row in reviews.mappings()
        ]
    result.memory = await recall(session, ctx, kinds, now)
    return result
