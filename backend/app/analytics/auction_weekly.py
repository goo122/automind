"""Fixed, project-scoped weekly auction comparison and matching deal drill-down."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.disposition import BEIJING, MIN_INVENTORY_DAYS, DispositionBatch
from app.core.errors import AppError

WeeklyDimension = Literal["region", "model"]
WeeklyPeriod = Literal["current", "previous"]


class AuctionWeek(BaseModel):
    start: date
    end: date


class AuctionWeeks(BaseModel):
    current: AuctionWeek
    previous: AuctionWeek


class AuctionCounts(BaseModel):
    total: int
    completed: int
    unsold: int
    cancelled: int
    completion_rate_pct: float | None


class AuctionWeeklyGroup(BaseModel):
    region: str | None
    brand: str | None
    model_name: str | None
    current: AuctionCounts
    previous: AuctionCounts
    contribution_pp: float | None


class AuctionWeeklyComparison(BaseModel):
    weeks: AuctionWeeks
    dimension: WeeklyDimension
    coverage_confirmed: bool
    batch_ref: str | None
    current: AuctionCounts
    previous: AuctionCounts
    change_pp: float | None
    groups: list[AuctionWeeklyGroup]


class AuctionWeeklyDeal(BaseModel):
    deal_no: str
    vin: str
    brand: str
    model_name: str
    region: str
    deal_date: date
    deal_status: Literal["completed", "unsold", "cancelled"]
    final_price_yuan: Decimal | None
    has_disposition: bool


class AuctionWeeklyDeals(BaseModel):
    week: AuctionWeek
    items: list[AuctionWeeklyDeal]
    has_more: bool


def closed_weeks(week_end: date | None) -> AuctionWeeks:
    today = datetime.now(BEIJING).date()
    current_monday = today - timedelta(days=today.weekday())
    end = week_end or current_monday - timedelta(days=1)
    if end >= current_monday or end.weekday() != 6 or end.toordinal() < 14:
        raise AppError(
            status_code=422,
            code="WEEK_END_INVALID",
            message="Choose the Sunday of a completed business week",
        )
    return AuctionWeeks(
        current=AuctionWeek(start=end - timedelta(days=6), end=end),
        previous=AuctionWeek(start=end - timedelta(days=13), end=end - timedelta(days=7)),
    )


def _counts(completed: int, unsold: int, cancelled: int) -> AuctionCounts:
    total = completed + unsold + cancelled
    return AuctionCounts(
        total=total,
        completed=completed,
        unsold=unsold,
        cancelled=cancelled,
        completion_rate_pct=round(100 * completed / total, 2) if total else None,
    )


async def compare_auction_weeks(
    session: AsyncSession,
    *,
    weeks: AuctionWeeks,
    dimension: WeeklyDimension,
    batch: DispositionBatch | None,
) -> AuctionWeeklyComparison:
    rows = (
        (
            await session.execute(
                text("""
        SELECT
            CASE WHEN :by_region THEN region END AS region,
            CASE WHEN NOT :by_region THEN brand END AS brand,
            CASE WHEN NOT :by_region THEN model_name END AS model_name,
            count(*) FILTER (WHERE deal_date >= :boundary AND deal_status = 'completed') AS c_done,
            count(*) FILTER (WHERE deal_date >= :boundary AND deal_status = 'unsold') AS c_unsold,
            count(*) FILTER (WHERE deal_date >= :boundary AND deal_status = 'cancelled')
                AS c_cancel,
            count(*) FILTER (WHERE deal_date < :boundary AND deal_status = 'completed') AS p_done,
            count(*) FILTER (WHERE deal_date < :boundary AND deal_status = 'unsold') AS p_unsold,
            count(*) FILTER (WHERE deal_date < :boundary AND deal_status = 'cancelled') AS p_cancel
        FROM public.v_analytics_auction_deals
        WHERE deal_date BETWEEN :date_from AND :date_through
        GROUP BY 1, 2, 3
    """),
                {
                    "date_from": weeks.previous.start,
                    "date_through": weeks.current.end,
                    "boundary": weeks.current.start,
                    "by_region": dimension == "region",
                },
            )
        )
        .mappings()
        .all()
    )

    current = _counts(
        sum(r["c_done"] for r in rows),
        sum(r["c_unsold"] for r in rows),
        sum(r["c_cancel"] for r in rows),
    )
    previous = _counts(
        sum(r["p_done"] for r in rows),
        sum(r["p_unsold"] for r in rows),
        sum(r["p_cancel"] for r in rows),
    )
    covered = (
        batch is not None
        and batch.deals_from <= weeks.previous.start
        and batch.deals_through >= weeks.current.end
    )
    comparable = covered and current.total > 0 and previous.total > 0
    groups = [
        AuctionWeeklyGroup(
            region=r["region"],
            brand=r["brand"],
            model_name=r["model_name"],
            current=_counts(r["c_done"], r["c_unsold"], r["c_cancel"]),
            previous=_counts(r["p_done"], r["p_unsold"], r["p_cancel"]),
            contribution_pp=round(
                100 * (r["c_done"] / current.total - r["p_done"] / previous.total), 2
            )
            if comparable
            else None,
        )
        for r in rows
    ]
    groups.sort(
        key=lambda g: (
            -abs(g.contribution_pp or 0),
            -g.current.total,
            g.region or "",
            g.brand or "",
            g.model_name or "",
        )
    )
    return AuctionWeeklyComparison(
        weeks=weeks,
        dimension=dimension,
        coverage_confirmed=covered,
        batch_ref=batch.batch_ref if covered and batch else None,
        current=current,
        previous=previous,
        groups=groups,
        change_pp=round(
            100 * (current.completed / current.total - previous.completed / previous.total), 2
        )
        if comparable
        else None,
    )


async def list_auction_week_deals(
    session: AsyncSession,
    *,
    week: AuctionWeek,
    region: str | None,
    brand: str | None,
    model_name: str | None,
    offset: int,
    limit: int,
) -> AuctionWeeklyDeals:
    rows = (
        (
            await session.execute(
                text("""
        SELECT d.deal_no, d.vin, d.brand, d.model_name, d.region, d.deal_status, d.deal_date,
               d.final_price_yuan,
               EXISTS (SELECT 1 FROM public.v_analytics_vehicle_inventory v
                       WHERE upper(v.vin) = upper(d.vin) AND v.inventory_days >= :min_age
                         AND v.status IN ('in_stock', 'in_auction')) AS has_disposition
        FROM public.v_analytics_auction_deals d
        WHERE d.deal_date BETWEEN :date_from AND :date_through
          AND (CAST(:region AS text) IS NULL OR d.region = :region)
          AND (CAST(:brand AS text) IS NULL OR d.brand = :brand)
          AND (CAST(:model AS text) IS NULL OR d.model_name = :model)
        ORDER BY d.deal_date DESC, d.deal_no ASC
        LIMIT :limit OFFSET :offset
    """),
                {
                    "date_from": week.start,
                    "date_through": week.end,
                    "region": region,
                    "brand": brand,
                    "model": model_name,
                    "limit": limit + 1,
                    "offset": offset,
                    "min_age": MIN_INVENTORY_DAYS,
                },
            )
        )
        .mappings()
        .all()
    )
    return AuctionWeeklyDeals(
        week=week,
        items=[AuctionWeeklyDeal.model_validate(dict(row)) for row in rows[:limit]],
        has_more=len(rows) > limit,
    )
