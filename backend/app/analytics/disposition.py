"""Fixed-scope evidence for the aged-inventory disposition workflow."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError

MIN_INVENTORY_DAYS = 30
MIN_COMPARABLES = 5
BEIJING = timezone(timedelta(hours=8))
ActiveVehicleStatus = Literal["in_stock", "in_auction"]
VehicleStatus = Literal["in_stock", "in_auction", "sold", "withdrawn"]
VehicleVin = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=32,
        pattern=r"^[A-Za-z0-9-]+$",
    ),
]


class DispositionBatchInput(BaseModel):
    batch_ref: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    inventory_as_of: date
    deals_from: date
    deals_through: date
    synced_at: AwareDatetime

    @model_validator(mode="after")
    def check_coverage(self) -> DispositionBatchInput:
        now = datetime.now(BEIJING)
        if self.synced_at > now:
            raise ValueError("Synchronization time cannot be in the future")
        sync_date = self.synced_at.astimezone(BEIJING).date()
        if self.deals_from > self.deals_through:
            raise ValueError("Deal coverage start must be on or before its end")
        if max(self.inventory_as_of, self.deals_through) > sync_date:
            raise ValueError("Source dates cannot be later than the synchronization date")
        return self


class DispositionBatch(DispositionBatchInput):
    confirmed_at: datetime
    confirmed_by: UUID


class DispositionCoverage(BaseModel):
    business_date: date
    window_start: date
    batch: DispositionBatch | None
    inventory_current: bool
    deals_complete: bool


class DispositionVehicle(BaseModel):
    vin: str
    brand: str
    model_name: str
    model_year: int
    fuel_type: str
    mileage_km: int
    condition_grade: str
    battery_soh: Decimal | None
    region: str
    status: VehicleStatus
    reserve_price_yuan: Decimal
    inventory_days: int
    updated_at: datetime
    unsold_count: int | None
    latest_deal_date: date | None


class DispositionCandidates(BaseModel):
    coverage: DispositionCoverage
    items: list[DispositionVehicle]
    has_more: bool


class DispositionDeal(BaseModel):
    deal_no: str
    masked_vin: str
    brand: str
    model_name: str
    region: str
    deal_date: date
    deal_status: Literal["completed", "unsold", "cancelled"]
    reserve_price_yuan: Decimal
    final_price_yuan: Decimal | None


class ComparableSales(BaseModel):
    count: int
    minimum_yuan: Decimal | None = None
    median_yuan: Decimal | None = None
    maximum_yuan: Decimal | None = None
    samples: list[DispositionDeal]


class DispositionEvidence(BaseModel):
    coverage: DispositionCoverage
    vehicle: DispositionVehicle
    history: list[DispositionDeal]
    comparables: ComparableSales
    can_submit: bool
    retrieved_at: datetime


_COVERAGE_COLUMNS = (
    "batch_ref, inventory_as_of, deals_from, deals_through, synced_at, confirmed_at, confirmed_by"
)
_DEAL_COLUMNS = """
    deal_no, '…' || right(vin, 4) AS masked_vin, brand, model_name, region,
    deal_date, deal_status, reserve_price_yuan, final_price_yuan
"""
_VEHICLE_SELECT = """
    SELECT v.vin, v.brand, v.model_name, v.model_year, v.fuel_type, v.mileage_km,
           v.condition_grade, v.battery_soh, v.region, v.status, v.reserve_price_yuan,
           v.inventory_days, v.updated_at, d.unsold_count, d.latest_deal_date
    FROM public.analytics_vehicle_inventory v
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (
                   WHERE deal_status = 'unsold' AND deal_date >= :window_start
               ) AS unsold_count, max(deal_date) AS latest_deal_date
        FROM public.analytics_auction_deals
        WHERE tenant_id = v.tenant_id AND project_id = v.project_id
          AND upper(vin) = upper(v.vin) AND deal_date <= :business_date
    ) d
"""


async def get_coverage(session: AsyncSession, now: datetime) -> DispositionCoverage:
    business_date = now.astimezone(BEIJING).date()
    window_start = business_date - timedelta(days=89)
    row = (
        (
            await session.execute(
                text(f"""
                    SELECT {_COVERAGE_COLUMNS} FROM public.vehicle_disposition_batches b
                    WHERE NOT EXISTS (
                        SELECT 1 FROM public.enterprise_events e
                        WHERE e.stream IN ('dms.vehicle','auction.result')
                          AND e.received_at > b.confirmed_at
                    )
                """)
            )
        )
        .mappings()
        .one_or_none()
    )
    batch = DispositionBatch.model_validate(dict(row)) if row is not None else None
    return DispositionCoverage(
        business_date=business_date,
        window_start=window_start,
        batch=batch,
        inventory_current=batch is not None and batch.inventory_as_of == business_date,
        deals_complete=(
            batch is not None
            and batch.deals_from <= window_start
            and batch.deals_through >= business_date
        ),
    )


async def confirm_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    actor_id: UUID,
    body: DispositionBatchInput,
    request_id: str,
) -> DispositionBatch:
    params = {
        **body.model_dump(),
        "tenant_id": tenant_id,
        "project_id": project_id,
        "actor_id": actor_id,
        "request_id": request_id,
    }
    row = (
        (
            await session.execute(
                text(f"""
        INSERT INTO public.vehicle_disposition_batches (
            tenant_id, project_id, batch_ref, inventory_as_of, deals_from,
            deals_through, synced_at, confirmed_by
        ) VALUES (
            :tenant_id, :project_id, :batch_ref, :inventory_as_of, :deals_from,
            :deals_through, :synced_at, :actor_id
        )
        ON CONFLICT (tenant_id, project_id) DO UPDATE SET
            batch_ref = EXCLUDED.batch_ref, inventory_as_of = EXCLUDED.inventory_as_of,
            deals_from = EXCLUDED.deals_from, deals_through = EXCLUDED.deals_through,
            synced_at = EXCLUDED.synced_at, confirmed_by = EXCLUDED.confirmed_by,
            confirmed_at = now()
        WHERE vehicle_disposition_batches.synced_at <= EXCLUDED.synced_at
        RETURNING {_COVERAGE_COLUMNS}
    """),
                params,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AppError(
            status_code=409,
            code="DISPOSITION_BATCH_OLDER",
            message="A newer data batch is already confirmed",
        )
    await session.execute(
        text("""
        INSERT INTO public.inventory_counts
            (tenant_id,project_id,day,batch_ref,synced_at,units,aged,vehicles)
        SELECT :tenant_id,:project_id,:inventory_as_of,:batch_ref,:synced_at,count(*),
            count(*) FILTER (WHERE inventory_days>=30),
            coalesce(jsonb_agg(jsonb_build_object(
                'vin',vin,'city',region,'brand',brand,'model',model_name,
                'status',status,'amount',reserve_price_yuan
            ) ORDER BY vin),'[]'::jsonb)
        FROM public.analytics_vehicle_inventory WHERE status IN ('in_stock','in_auction')
        ON CONFLICT (tenant_id,project_id,day,batch_ref) DO UPDATE SET
            synced_at=excluded.synced_at, units=excluded.units, aged=excluded.aged,
            vehicles=excluded.vehicles
        """),
        params,
    )
    await session.execute(
        text("""
        INSERT INTO public.audit_events (
            tenant_id, project_id, actor_id, action, resource_type, resource_id,
            result, request_id, metadata_json
        ) VALUES (
            :tenant_id, :project_id, :actor_id, 'disposition.batch_confirmed',
            'project', :project_id, 'succeeded', :request_id,
            jsonb_build_object('batch_ref', CAST(:batch_ref AS text),
                'inventory_as_of', CAST(:inventory_as_of AS date),
                'deals_from', CAST(:deals_from AS date),
                'deals_through', CAST(:deals_through AS date))
        )
    """),
        params,
    )
    return DispositionBatch.model_validate(dict(row))


async def list_candidates(
    session: AsyncSession,
    *,
    region: str | None,
    status: ActiveVehicleStatus | None,
    search: str | None,
    offset: int,
    limit: int,
    minimum_days: int = MIN_INVENTORY_DAYS,
    soh_below: Decimal | None = None,
    fuel: str | None = None,
    exact_vin: str | None = None,
    deal_no: str | None = None,
) -> DispositionCandidates:
    coverage = await get_coverage(session, datetime.now(BEIJING))
    rows = (
        (
            await session.execute(
                text(f"""
        {_VEHICLE_SELECT}
        WHERE v.status IN ('in_stock', 'in_auction') AND v.inventory_days >= :minimum_days
          AND (CAST(:soh AS numeric) IS NULL OR v.battery_soh < :soh)
          AND (CAST(:fuel AS text) IS NULL OR v.fuel_type = :fuel
               OR (:fuel = 'new' AND v.fuel_type IN ('ev','phev')))
          AND (CAST(:vin AS text) IS NULL OR upper(v.vin) = :vin)
          AND (CAST(:deal AS text) IS NULL OR EXISTS (
              SELECT 1 FROM public.analytics_auction_deals a
              WHERE upper(a.deal_no) = :deal AND upper(a.vin) = upper(v.vin)
          ))
          AND (CAST(:status AS text) IS NULL OR v.status = :status)
          AND (CAST(:region AS text) IS NULL OR v.region = :region)
          AND (CAST(:search AS text) IS NULL OR strpos(lower(v.vin), :search) > 0
               OR strpos(lower(v.brand || ' ' || v.model_name), :search) > 0)
        ORDER BY CASE WHEN :deals_complete THEN d.unsold_count END DESC NULLS LAST,
                 v.inventory_days DESC, v.vin ASC
        LIMIT :row_limit OFFSET :offset
    """),
                {
                    "window_start": coverage.window_start,
                    "business_date": coverage.business_date,
                    "minimum_days": minimum_days,
                    "soh": soh_below,
                    "fuel": fuel,
                    "vin": exact_vin,
                    "deal": deal_no,
                    "deals_complete": coverage.deals_complete,
                    "status": status,
                    "region": region,
                    "search": search.lower() if search else None,
                    "row_limit": limit + 1,
                    "offset": offset,
                },
            )
        )
        .mappings()
        .all()
    )
    items = [
        DispositionVehicle.model_validate(
            {
                **row,
                "unsold_count": row["unsold_count"] if coverage.deals_complete else None,
            }
        )
        for row in rows[:limit]
    ]
    return DispositionCandidates(coverage=coverage, items=items, has_more=len(rows) > limit)


async def get_evidence(session: AsyncSession, vin: str) -> DispositionEvidence:
    now = datetime.now(BEIJING)
    coverage = await get_coverage(session, now)
    params = {
        "vin": vin,
        "window_start": coverage.window_start,
        "business_date": coverage.business_date,
    }
    vehicles = (
        (
            await session.execute(
                text(f"""
        {_VEHICLE_SELECT}
        WHERE upper(v.vin) = :vin
        LIMIT 2
    """),
                params,
            )
        )
        .mappings()
        .all()
    )
    if not vehicles:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Vehicle not found")
    if len(vehicles) != 1:
        raise AppError(
            status_code=409,
            code="DISPOSITION_AMBIGUOUS_VIN",
            message="Multiple records match this vehicle identifier",
        )
    row = vehicles[0]
    vehicle = DispositionVehicle.model_validate(
        {
            **row,
            "unsold_count": row["unsold_count"] if coverage.deals_complete else None,
        }
    )
    history_rows = (
        (
            await session.execute(
                text(f"""
        SELECT {_DEAL_COLUMNS} FROM public.analytics_auction_deals
        WHERE upper(vin) = :vin AND deal_date BETWEEN :window_start AND :business_date
        ORDER BY deal_date DESC, deal_no ASC LIMIT 20
    """),
                params,
            )
        )
        .mappings()
        .all()
    )
    comparable_rows = (
        (
            await session.execute(
                text(f"""
        WITH matched AS MATERIALIZED (
            SELECT {_DEAL_COLUMNS} FROM public.analytics_auction_deals
            WHERE upper(vin) <> :vin AND brand = :brand AND model_name = :model_name
              AND fuel_type = :fuel_type AND region = :region
              AND deal_date BETWEEN :window_start AND :business_date
              AND deal_status = 'completed' AND final_price_yuan > 0
        ), stats AS (
            SELECT count(*) AS sample_count, min(final_price_yuan) AS minimum_yuan,
                   round(percentile_cont(0.5) WITHIN GROUP (
                       ORDER BY final_price_yuan
                   )::numeric, 2) AS median_yuan,
                   max(final_price_yuan) AS maximum_yuan
            FROM matched
        )
        SELECT matched.*, stats.* FROM matched CROSS JOIN stats
        ORDER BY deal_date DESC, deal_no ASC LIMIT 10
    """),
                {
                    **params,
                    "brand": vehicle.brand,
                    "model_name": vehicle.model_name,
                    "fuel_type": vehicle.fuel_type,
                    "region": vehicle.region,
                },
            )
        )
        .mappings()
        .all()
    )
    stats = comparable_rows[0] if comparable_rows else {}
    count = int(stats.get("sample_count", 0))
    display_stats = coverage.deals_complete and count >= MIN_COMPARABLES
    return DispositionEvidence(
        coverage=coverage,
        vehicle=vehicle,
        history=[DispositionDeal.model_validate(dict(item)) for item in history_rows],
        comparables=ComparableSales(
            count=count,
            minimum_yuan=stats.get("minimum_yuan") if display_stats else None,
            median_yuan=stats.get("median_yuan") if display_stats else None,
            maximum_yuan=stats.get("maximum_yuan") if display_stats else None,
            samples=[DispositionDeal.model_validate(dict(item)) for item in comparable_rows],
        ),
        can_submit=(
            coverage.inventory_current
            and coverage.deals_complete
            and vehicle.status in ("in_stock", "in_auction")
            and vehicle.inventory_days >= MIN_INVENTORY_DAYS
        ),
        retrieved_at=now,
    )


async def get_deal(session: AsyncSession, deal_no: str) -> DispositionDeal:
    row = (
        (
            await session.execute(
                text(f"""
        SELECT {_DEAL_COLUMNS} FROM public.analytics_auction_deals WHERE deal_no = :deal_no
    """),
                {"deal_no": deal_no},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Auction deal not found")
    return DispositionDeal.model_validate(dict(row))
