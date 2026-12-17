"""Bounded project snapshot used by charts, drill-down and CSV alike."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import permissions as perm
from app.analytics.disposition import BEIJING, get_coverage
from app.core.errors import AppError


class BoardRow(BaseModel):
    ref: str
    day: date | None = None
    city: str = ""
    brand: str = ""
    model: str = ""
    status: str = ""
    category: str = ""
    amount: Decimal | None = None
    age: int | None = None
    soh: Decimal | None = None
    hours: Decimal | None = None
    delivery: str | None = None
    calls: int | None = None
    tokens: int | None = None
    token_limit: int | None = None
    cost_limit: Decimal | None = None


class BoardPeriod(BaseModel):
    start: date
    end: date
    confirmed: bool = False


class Dashboard(BaseModel):
    current: BoardPeriod
    previous: BoardPeriod
    annual: BoardPeriod
    as_of: datetime
    snapshot: date | None = None
    batch: str | None = None
    sales: list[BoardRow] | None = None
    stock: list[BoardRow] | None = None
    orders: list[BoardRow] | None = None
    claims: list[BoardRow] | None = None
    delivery_visible: bool = False
    usage: list[BoardRow] | None = None
    budgets: list[BoardRow] | None = None


def last_year(day: date) -> date:
    return day.replace(year=day.year - 1, day=min(day.day, monthrange(day.year - 1, day.month)[1]))


async def dashboard(
    session: AsyncSession, permissions: frozenset[str], start: date | None, end: date | None
) -> Dashboard:
    now = datetime.now(BEIJING)
    end = end or now.date()
    start = start or end - timedelta(days=29)
    if start.year < 1901 or start > end or end > now.date() or (end - start).days >= 366:
        raise AppError(
            status_code=422,
            code="INVALID_PERIOD",
            message="请选择不晚于今天且不超过 366 天的日期范围。",
        )
    span = end - start + timedelta(days=1)
    result = Dashboard(
        current=BoardPeriod(start=start, end=end),
        previous=BoardPeriod(start=start - span, end=start - timedelta(days=1)),
        annual=BoardPeriod(start=last_year(start), end=last_year(end)),
        as_of=now,
    )
    params = {
        "start": start,
        "end": end,
        "prev": result.previous.start,
        "annual": result.annual.start,
        "annual_end": result.annual.end,
    }

    async def rows(sql: str) -> list[BoardRow]:
        records = (await session.execute(text(sql + " LIMIT 10001"), params)).mappings().all()
        if len(records) > 10000:
            raise AppError(
                status_code=422,
                code="BOARD_TOO_LARGE",
                message="单项明细超过一万条，请缩短周期或使用专项台账。",
            )
        return [BoardRow.model_validate(dict(r)) for r in records]

    if perm.PERM_PROJECT_QA_QUERY in permissions:
        batch = (await get_coverage(session, now)).batch
        if batch:
            result.batch = batch.batch_ref
            result.snapshot = batch.inventory_as_of
            for period in (result.current, result.previous, result.annual):
                period.confirmed = (
                    batch.deals_from <= period.start and batch.deals_through >= period.end
                )
        result.delivery_visible = perm.PERM_PROJECT_DELIVERY in permissions
        delivery = (
            """
            , CASE WHEN d.deal_status <> 'completed' THEN NULL
                WHEN r.finished_at IS NOT NULL THEN '已交割'
                WHEN r.due_date IS NULL THEN '待登记'
                WHEN r.due_date < :today THEN '逾期' ELSE '办理中' END AS delivery
        """
            if result.delivery_visible
            else ""
        )
        join = (
            "LEFT JOIN public.delivery_records r ON r.deal_id=d.id"
            if result.delivery_visible
            else ""
        )
        params["today"] = now.date()
        result.sales = await rows(f"""
            SELECT d.deal_no AS ref,d.deal_date AS day,d.region AS city,d.brand,
                   d.model_name AS model,d.deal_status AS status,d.fuel_type AS category,
                   d.final_price_yuan AS amount
                   {delivery}
            FROM public.analytics_auction_deals d {join}
            WHERE d.deal_date BETWEEN :prev AND :end OR d.deal_date BETWEEN :annual AND :annual_end
            ORDER BY d.deal_date DESC,d.deal_no
        """)
        result.stock = await rows("""
            SELECT '…'||right(vin,4) AS ref,region AS city,brand,model_name AS model,status,
                   fuel_type AS category,reserve_price_yuan AS amount,
                   inventory_days AS age,battery_soh AS soh
            FROM public.analytics_vehicle_inventory WHERE status IN ('in_stock','in_auction')
            ORDER BY inventory_days DESC,vin
        """)
        if perm.PERM_PROJECT_AGENT_WORK_ORDER_CREATE in permissions:
            result.orders = await rows("""
                SELECT w.order_no AS ref,(w.created_at AT TIME ZONE 'Asia/Shanghai')::date AS day,
                    coalesce(v.region,'未知') AS city,coalesce(v.brand,'未知') AS brand,
                    coalesce(v.model_name,'未知') AS model,w.status,w.issue_type AS category,
                    w.estimated_cost_yuan AS amount,
                    round(extract(epoch FROM (CASE WHEN w.status='closed' THEN w.closed_at
                          ELSE now() END-w.created_at))/3600,2) AS hours
                FROM public.after_sales_work_orders w
                LEFT JOIN public.analytics_vehicle_inventory v ON v.vin=w.vin
                WHERE (w.created_at AT TIME ZONE 'Asia/Shanghai')::date BETWEEN :start AND :end
                ORDER BY w.created_at DESC,w.order_no
            """)
            result.claims = await rows("""
                SELECT c.claim_no AS ref,c.reported_at AS day,coalesce(v.region,'未知') AS city,
                    coalesce(v.brand,'未知') AS brand,c.model_name AS model,c.status,
                    c.claim_category AS category,c.claim_amount_yuan AS amount
                FROM public.analytics_warranty_claims c
                LEFT JOIN public.analytics_vehicle_inventory v ON v.vin=c.vin
                WHERE c.reported_at BETWEEN :start AND :end ORDER BY c.reported_at DESC,c.claim_no
            """)
    if perm.PERM_PROJECT_KB_MANAGE in permissions:
        result.usage = await rows("""
            SELECT call_kind AS ref,budget_date AS day,status,count(*) AS calls,
                   sum(settled_tokens) AS tokens,sum(settled_cost_micro)::numeric/1000000 AS amount
            FROM public.model_call_records WHERE budget_date BETWEEN :start AND :end
            GROUP BY budget_date,call_kind,status ORDER BY budget_date DESC,call_kind,status
        """)
    if perm.PERM_TENANT_AUDIT_READ in permissions:
        result.budgets = await rows("""
            SELECT '租户日预算' AS ref,budget_date AS day,limit_tokens AS token_limit,
                limit_cost_micro::numeric/1000000 AS cost_limit,spent_tokens AS tokens,
                spent_cost_micro::numeric/1000000 AS amount
            FROM public.tenant_daily_budgets WHERE budget_date BETWEEN :start AND :end
            ORDER BY budget_date DESC
        """)
    if result.sales is None and result.budgets is None and result.usage is None:
        raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="无经营看板访问权限")
    return result
