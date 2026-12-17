"""Evidence-backed decisions for the last four completed 30-day windows."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext
from app.analytics.disposition import BEIJING, MIN_COMPARABLES, get_coverage
from app.core.errors import AppError
from app.core.idempotency import compute_request_hash

Metric = Literal["rate", "stock", "claims"]
DIMENSIONS = ("city", "model", "brand")
DAY = timedelta(days=1)
WINDOW = 30 * DAY
MIN_SAMPLE = 5


class Observation(BaseModel):
    day: date
    value: float | None
    samples: int
    gap: str


class Evidence(BaseModel):
    ref: str
    vin: str
    city: str
    model: str
    brand: str
    day: date
    status: str
    amount: Decimal | None


class Contribution(BaseModel):
    group: str
    current: int
    previous: int
    delta: float | None


class Finding(BaseModel):
    metric: Metric
    trend: list[Observation]
    delta: float | None
    alert: bool
    suggestion: str
    hypothesis: str
    groups: dict[str, list[Contribution]]
    evidence: list[Evidence]

    @property
    def fingerprint(self) -> str:
        return compute_request_hash(self.model_dump(mode="json"))


class Risk(BaseModel):
    vin: str
    model: str
    city: str
    age: int
    grade: str
    soh: Decimal | None
    reserve: Decimal
    unsold: int | None
    samples: int
    low: Decimal | None
    median: Decimal | None
    high: Decimal | None
    factors: dict[str, int | None]
    points: int
    suggestion: str


class InsightDecision(BaseModel):
    metric: Metric
    baseline_day: date
    accepted: bool
    note: str
    suggestion: str
    baseline: Decimal | None
    followup: Decimal | None
    decided_at: datetime
    reviewed_at: datetime | None


class Feedback(BaseModel):
    metric: Metric
    fingerprint: str = Field(min_length=64, max_length=64)
    accepted: bool
    note: str = Field(min_length=1, max_length=300, pattern=r"\S")


class Insights(BaseModel):
    today: date
    findings: list[Finding]
    fingerprints: dict[str, str]
    risks: list[Risk]
    inventory_current: bool
    deals_complete: bool
    decisions: list[InsightDecision]


def observation(metric: Metric, day: date, rows: list[Evidence], confirmed: bool) -> Observation:
    n = len(rows)
    if metric == "rate":
        value = round(100 * sum(r.status == "completed" for r in rows) / n, 2) if n else None
    else:
        value = float(sum((r.amount or Decimal(0)) for r in rows)) if n else None
    gap = "成交覆盖未确认" if not confirmed else ""
    if n < MIN_SAMPLE:
        gap = (gap + " · " if gap else "") + "不足 5 单"
    return Observation(day=day, value=value, samples=n, gap=gap)


def breakdown(
    metric: Metric, rows: list[Evidence], boundary: date, delta: float | None, dimension: str
) -> list[Contribution]:
    # Use the weekly report definition: each group's wins / all auction outcomes.
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    values: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    totals = [0, 0]
    for r in rows:
        i = int(r.day > boundary)
        key = getattr(r, dimension)
        totals[i] += 1
        counts[key][i] += 1
        if metric == "claims":
            values[key][i] += r.amount or Decimal(0)
        else:
            values[key][i] += int(metric == "stock" or r.status == "completed")
    result = []
    for group, (prev, cur) in values.items():
        change = None
        if delta is not None:
            raw = 100 * (cur / totals[1] - prev / totals[0]) if metric == "rate" else cur - prev
            change = float(round(raw, 2))
        result.append(
            Contribution(
                group=group, previous=counts[group][0], current=counts[group][1], delta=change
            )
        )
    result.sort(key=lambda g: (-abs(g.delta or 0), g.group))
    if result and delta is not None:
        # Allocate the rounding residual to the largest absolute contributor.
        result[0].delta = round(delta - sum(g.delta or 0 for g in result[1:]), 2)
    return result


def diagnose(metric: Metric, trend: list[Observation], rows: list[Evidence]) -> Finding:
    prev, cur = trend[-2:]
    comparable = not prev.gap and not cur.gap and prev.value is not None and cur.value is not None
    delta = (
        round(cur.value - prev.value, 2)
        if comparable and cur.value is not None and prev.value is not None
        else None
    )
    alert = False
    if delta is not None:
        alert = (
            abs(delta) >= 5
            if metric == "rate"
            else bool(prev.value and Decimal(str(abs(delta))) * 5 >= Decimal(str(prev.value)))
        )
    groups = (
        {d: breakdown(metric, rows, prev.day, delta, d) for d in DIMENSIONS}
        if metric != "stock" or len(rows) == (prev.value or 0) + (cur.value or 0)
        else {}
    )
    hypothesis = {
        "rate": "核实车源结构、取消原因和保留价是否变化。",
        "stock": "核实入库批次、上拍节奏及滞销车辆是否变化。",
        "claims": "核实大额个案、报案量及集中补录的影响。",
    }[metric]
    if delta is None:
        suggestion = {
            "rate": "补核两期拍卖覆盖和有效单量，再判断成交率。",
            "stock": "登记期末库存快照，保留连续可比批次。",
            "claims": "核实报案记录是否完整，补齐样本后复核。",
        }[metric]
    elif metric != "rate" and not prev.value:
        suggestion = "上期为零，核对新增记录，不计算相对变化。"
    elif not alert:
        suggestion = "未触发试点阈值，保持观察并在下一周期复核。"
    elif metric == "rate":
        suggestion = (
            "复核主要负贡献组的流拍和取消单。"
            if delta < 0
            else "抽查主要增长组的成交条件是否可持续。"
        )
    elif metric == "stock":
        suggestion = (
            "优先复检长库龄及重复流拍车辆。" if delta > 0 else "核对出库记录和后续可售车源。"
        )
    else:
        suggestion = (
            "按高贡献组逐笔复核大额报案。" if delta > 0 else "核查是否存在迟报、漏报或未同步案件。"
        )
    return Finding(
        metric=metric,
        trend=trend,
        delta=delta,
        alert=alert,
        groups=groups,
        evidence=rows,
        hypothesis=hypothesis,
        suggestion=suggestion,
    )


def risk(row: dict, covered: bool) -> Risk:
    low, median, high = row.pop("prices")
    if not covered or row["samples"] < MIN_COMPARABLES:
        low = median = high = None
    if not covered:
        row["unsold"] = None
    age = row["age"]
    weak = row["soh"] is not None and row["soh"] < 85
    poor = row["grade"] in ("C", "D")
    condition: int | None = 20 if poor or weak else 10 if row["grade"] == "B" else 0
    if row.pop("electric") and row["soh"] is None and not poor:
        condition = None
    factors = {
        "库龄": 30 if age >= 60 else 20 if age >= 30 else 10 if age >= 15 else 0,
        "流拍": min(30, 10 * row["unsold"]) if covered else None,
        "价格": (
            20
            if row["reserve"] > median * Decimal("1.10")
            else 10
            if row["reserve"] > median
            else 0
        )
        if median
        else None,
        "车况": condition,
    }
    if not median:
        advice = "样本或覆盖不足，暂不报价。请补充同类成交和独立估值。"
    elif weak or poor or condition is None:
        advice = "车况需复检，参考区间下半段，核实检测和维修成本后再定价。"
    else:
        advice = "以同类成交中位价为核价起点，核对里程及配置差异。"
    return Risk(
        **row,
        low=low,
        median=median,
        high=high,
        factors=factors,
        points=sum(v or 0 for v in factors.values()),
        suggestion=advice,
    )


async def inventory_risks(session: AsyncSession, today: date, covered: bool) -> list[Risk]:
    rows = await session.execute(
        text("""
        SELECT v.vin,v.model_name AS model,v.region AS city,v.inventory_days AS age,
          v.condition_grade AS grade,v.battery_soh AS soh,v.reserve_price_yuan AS reserve,
          v.fuel_type IN ('ev','phev') AS electric,
          (SELECT count(*) FROM public.analytics_auction_deals a
           WHERE upper(a.vin)=upper(v.vin) AND a.deal_status='unsold'
             AND a.deal_date BETWEEN :start AND :today) AS unsold,
          s.samples, ARRAY[s.low,s.median,s.high] AS prices
        FROM public.analytics_vehicle_inventory v
        CROSS JOIN LATERAL (
          SELECT count(*) AS samples,min(final_price_yuan) AS low,max(final_price_yuan) AS high,
              round(percentile_cont(0.5) WITHIN GROUP (
                  ORDER BY final_price_yuan)::numeric,2) AS median
          FROM public.analytics_auction_deals d
          WHERE d.brand=v.brand AND d.model_name=v.model_name AND d.region=v.region
            AND d.fuel_type=v.fuel_type AND upper(d.vin)<>upper(v.vin)
            AND d.deal_date BETWEEN :start AND :today AND d.deal_status='completed'
            AND d.final_price_yuan>0
        ) s
        WHERE v.status IN ('in_stock','in_auction')
    """),
        {"start": today - timedelta(days=89), "today": today},
    )
    return sorted(
        (risk(dict(row), covered) for row in rows.mappings()),
        key=lambda r: (-r.points, -r.age, r.vin),
    )


async def findings(session: AsyncSession, end: date) -> list[Finding]:
    batch = (await get_coverage(session, datetime.now(BEIJING))).batch
    dates = [end - i * WINDOW for i in (3, 2, 1, 0)]
    snapshot_rows = await session.execute(
        text("""
        SELECT DISTINCT ON (day) day,units,batch_ref,vehicles FROM public.inventory_counts
        WHERE day=ANY(CAST(:days AS date[])) ORDER BY day,synced_at DESC,batch_ref
    """),
        {"days": dates},
    )
    batches = {r.day: r for r in snapshot_rows}
    snapshots = [
        Observation(
            day=d,
            value=batches[d].units if d in batches else None,
            samples=int(d in batches),
            gap="" if d in batches else "缺期末快照",
        )
        for d in dates
    ]
    inventory = [
        Evidence(day=d, ref=batches[d].batch_ref, **vehicle)
        for d in dates[-2:]
        if d in batches
        for vehicle in batches[d].vehicles or []
    ]
    results = [diagnose("stock", snapshots, inventory)]
    params = {"start": dates[0] - WINDOW + DAY, "end": end}
    queries: tuple[tuple[Metric, str], ...] = (
        (
            "rate",
            """
            SELECT deal_no AS ref,vin,region AS city,brand,model_name AS model,
                   deal_date AS day,deal_status AS status,final_price_yuan AS amount
            FROM public.analytics_auction_deals WHERE deal_date BETWEEN :start AND :end
            ORDER BY deal_date DESC,deal_no
        """,
        ),
        (
            "claims",
            """
            SELECT c.claim_no AS ref,c.vin,coalesce(v.region,'未知') AS city,
                   coalesce(v.brand,'未知') AS brand,c.model_name AS model,
                   c.reported_at AS day,c.status,c.claim_amount_yuan AS amount
            FROM public.analytics_warranty_claims c
            LEFT JOIN public.analytics_vehicle_inventory v ON v.vin=c.vin
            WHERE c.reported_at BETWEEN :start AND :end ORDER BY c.reported_at DESC,c.claim_no
        """,
        ),
    )
    for metric, sql in queries:
        records = (await session.execute(text(sql + " LIMIT 10001"), params)).mappings().all()
        if len(records) > 10000:
            raise AppError(
                status_code=422,
                code="INSIGHTS_TOO_LARGE",
                message="分析窗口超过一万条记录，请使用专项台账。",
            )
        rows = [Evidence.model_validate(dict(r)) for r in records]
        trend = []
        for d in dates:
            confirmed = metric == "claims" or bool(
                batch and batch.deals_from <= d - WINDOW + DAY and batch.deals_through >= d
            )
            trend.append(
                observation(metric, d, [r for r in rows if d - WINDOW < r.day <= d], confirmed)
            )
        results.append(diagnose(metric, trend, [r for r in rows if r.day > dates[1]]))
    return [results[1], results[0], results[2]]


async def report(session: AsyncSession) -> Insights:
    now = datetime.now(BEIJING)
    coverage = await get_coverage(session, now)
    cards = await findings(session, now.date() - DAY)
    records = await session.execute(
        text("""
        SELECT * FROM public.decision_log ORDER BY decided_at DESC LIMIT 100
    """)
    )
    return Insights(
        today=now.date(),
        findings=cards,
        fingerprints={f.metric: f.fingerprint for f in cards},
        risks=await inventory_risks(session, now.date(), coverage.deals_complete),
        inventory_current=coverage.inventory_current,
        deals_complete=coverage.deals_complete,
        decisions=[InsightDecision.model_validate(dict(r)) for r in records.mappings()],
    )


async def record(session: AsyncSession, ctx: VerifiedContext, body: Feedback) -> InsightDecision:
    end = datetime.now(BEIJING).date() - DAY
    card = next(f for f in await findings(session, end) if f.metric == body.metric)
    if card.fingerprint != body.fingerprint:
        raise AppError(
            status_code=409, code="INSIGHTS_CHANGED", message="指标已变化，请刷新后核对。"
        )
    current = card.trend[-1]
    row = (
        (
            await session.execute(
                text("""
        INSERT INTO public.decision_log
            (tenant_id,project_id,user_id,metric,baseline_day,accepted,note,suggestion,baseline)
        VALUES (:tid,:pid,:uid,:metric,:day,:accepted,:note,:suggestion,:baseline)
        ON CONFLICT DO NOTHING RETURNING *
    """),
                {
                    "tid": ctx.tenant_id,
                    "pid": ctx.project_id,
                    "uid": ctx.user_id,
                    "metric": body.metric,
                    "day": end,
                    "accepted": body.accepted,
                    "note": body.note.strip(),
                    "suggestion": card.suggestion,
                    "baseline": None if current.gap else current.value,
                },
            )
        )
        .mappings()
        .first()
    )
    if not row:
        raise AppError(status_code=409, code="ALREADY_RECORDED", message="该期建议已记录，请刷新。")
    return InsightDecision.model_validate(dict(row))


async def review(session: AsyncSession, metric: Metric, day: date) -> InsightDecision:
    previous = (
        (
            await session.execute(
                text("""
        SELECT * FROM public.decision_log WHERE metric=:metric AND baseline_day=:day
        AND accepted FOR UPDATE
    """),
                {"metric": metric, "day": day},
            )
        )
        .mappings()
        .first()
    )
    if not previous:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="未找到已采纳记录。")
    if previous["reviewed_at"]:
        return InsightDecision.model_validate(dict(previous))
    # Skip the decision date itself so that both periods contain 30 complete days.
    end = day + DAY + WINDOW
    if datetime.now(BEIJING).date() <= end:
        raise AppError(
            status_code=409, code="PERIOD_OPEN", message="采纳后尚未满 30 个完整自然日。"
        )
    point = next(f for f in await findings(session, end) if f.metric == metric).trend[-1]
    if point.gap:
        raise AppError(status_code=409, code="INSUFFICIENT_DATA", message=point.gap)
    row = (
        (
            await session.execute(
                text("""
        UPDATE public.decision_log SET followup=:value,reviewed_at=now()
        WHERE metric=:metric AND baseline_day=:day RETURNING *
    """),
                {"metric": metric, "day": day, "value": point.value},
            )
        )
        .mappings()
        .one()
    )
    return InsightDecision.model_validate(dict(row))
