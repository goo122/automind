"""Scoped intake history and duplicate checks for after-sales work orders."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import WorkOrderItem
from app.analytics.disposition import VehicleStatus
from app.core.errors import AppError

_ISSUE_ALIASES = {"after_sales_prep": "reconditioning", "general": "general_inspection"}


def normalize_issue_type(value: str) -> str:
    return _ISSUE_ALIASES.get(value, value)


class IntakeVehicle(BaseModel):
    vin: str
    brand: str
    model_name: str
    status: VehicleStatus
    condition_grade: str
    mileage_km: int
    battery_soh: Decimal | None


ClaimStatus = Literal["open", "approved", "settled", "rejected"]


class IntakeClaim(BaseModel):
    claim_no: str
    claim_category: str
    claim_amount_yuan: Decimal
    status: ClaimStatus
    reported_at: date


class ClaimCase(IntakeClaim):
    vin: str
    model_name: str
    stage: str


class ClaimBucket(BaseModel):
    status: ClaimStatus
    count: int
    amount: Decimal


class ClaimPage(BaseModel):
    items: list[ClaimCase]
    has_more: bool
    distribution: list[ClaimBucket]


class ClaimFilters(BaseModel):
    search: str = Field(default="", max_length=120)
    status: ClaimStatus | None = None
    min_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    max_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    start_date: date | None = None
    end_date: date | None = None
    page: int = Field(default=1, ge=1, le=1000000)

    @model_validator(mode="after")
    def check_ranges(self) -> Self:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("报案起始日期不能晚于结束日期")
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("最低金额不能高于最高金额")
        return self


async def list_claims(session: AsyncSession, filters: ClaimFilters) -> ClaimPage:
    params = filters.model_dump(exclude={"page"})
    params["search"] = filters.search.strip()
    params["offset"] = (filters.page - 1) * 20
    where = """
            FROM public.analytics_warranty_claims w
            WHERE (strpos(upper(vin), upper(:search)) > 0
                OR strpos(upper(claim_no), upper(:search)) > 0
                OR strpos(upper(model_name), upper(:search)) > 0)
              AND (CAST(:status AS text) IS NULL OR status = :status)
              AND (CAST(:min_amount AS numeric) IS NULL OR claim_amount_yuan >= :min_amount)
              AND (CAST(:max_amount AS numeric) IS NULL OR claim_amount_yuan <= :max_amount)
              AND (CAST(:start_date AS date) IS NULL OR reported_at >= :start_date)
              AND (CAST(:end_date AS date) IS NULL OR reported_at <= :end_date)
    """
    totals = await session.execute(
        text(
            "SELECT status, count(*) AS count, sum(claim_amount_yuan) AS amount "
            + where
            + " GROUP BY status ORDER BY status"
        ),
        params,
    )
    result = await session.execute(
        text(
            """
            SELECT claim_no, vin, model_name, claim_category, claim_amount_yuan,
                   status, reported_at,
                   CASE WHEN status = 'open' THEN coalesce((
                       SELECT to_stage FROM public.claim_reviews WHERE claim_id = w.id
                       ORDER BY revision DESC LIMIT 1
                   ), 'open') ELSE status END AS stage
        """
            + where
            + " ORDER BY reported_at DESC, claim_no ASC LIMIT 21 OFFSET :offset"
        ),
        params,
    )
    rows = result.mappings().all()
    return ClaimPage(
        items=[ClaimCase(**row) for row in rows[:20]],
        has_more=len(rows) > 20,
        distribution=[ClaimBucket(**row) for row in totals.mappings()],
    )


class IntakeRequest(BaseModel):
    approval_id: UUID
    issue_type: str
    status: Literal["pending_approval", "approved_executed", "rejected", "failed", "expired"]
    created_at: datetime
    expires_at: datetime | None
    decision_note: str | None
    order_no: str | None


class IntakeHistory(BaseModel):
    vehicle: IntakeVehicle
    orders: list[WorkOrderItem]
    claims: list[IntakeClaim]
    my_requests: list[IntakeRequest]
    pending_issue_types: list[str]


async def get_intake_history(
    session: AsyncSession,
    vin: str,
    actor_id: UUID,
    reference_type: Literal["vin", "order", "deal"] = "vin",
) -> IntakeHistory:
    if reference_type != "vin":
        query = (
            "SELECT vin FROM public.after_sales_work_orders WHERE order_no = :number"
            if reference_type == "order"
            else "SELECT vin FROM public.analytics_auction_deals WHERE deal_no = :number"
        )
        matches = (await session.scalars(text(query), {"number": vin})).all()
        if len(matches) != 1 or not matches[0]:
            raise AppError(
                status_code=404, code="RESOURCE_NOT_FOUND", message="请核对单号及所属业务线"
            )
        vin = matches[0].upper()
    params = {"vin": vin, "actor_id": actor_id}
    vehicles = (
        (
            await session.execute(
                text("""
            SELECT vin, brand, model_name, status, condition_grade, mileage_km, battery_soh
            FROM public.analytics_vehicle_inventory WHERE upper(vin) = :vin LIMIT 2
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

    orders = (
        (
            await session.execute(
                text("""
            SELECT id, order_no, vin, issue_type, priority, description, estimated_cost_yuan,
                   status, created_by, approval_id, created_at
            FROM public.after_sales_work_orders WHERE upper(vin) = :vin
            ORDER BY created_at DESC, id ASC LIMIT 30
        """),
                params,
            )
        )
        .mappings()
        .all()
    )
    claims = (
        (
            await session.execute(
                text("""
            SELECT claim_no, claim_category, claim_amount_yuan, status, reported_at
            FROM public.analytics_warranty_claims WHERE upper(vin) = :vin
            ORDER BY reported_at DESC, claim_no ASC LIMIT 30
        """),
                params,
            )
        )
        .mappings()
        .all()
    )
    requests = (
        (
            await session.execute(
                text("""
            SELECT a.id AS approval_id, a.arguments_json->>'issue_type' AS issue_type,
                   a.created_at, a.expires_at, a.decision_note,
                   a.execution_result_json->>'order_no' AS order_no,
                   CASE WHEN a.status = 'pending_approval' AND a.expires_at <= now()
                        THEN 'expired' ELSE a.status END AS status
            FROM public.agent_tool_approvals a
            WHERE a.requester_user_id = :actor_id AND a.tool_name = 'create_after_sales_work_order'
              AND upper(a.arguments_json->>'vin') = :vin
            ORDER BY a.created_at DESC, a.id ASC LIMIT 30
        """),
                params,
            )
        )
        .mappings()
        .all()
    )
    pending = (
        (
            await session.execute(
                text("""
            SELECT DISTINCT arguments_json->>'issue_type' AS issue_type
            FROM public.agent_tool_approvals
            WHERE tool_name = 'create_after_sales_work_order' AND status = 'pending_approval'
              AND upper(arguments_json->>'vin') = :vin
              AND (expires_at IS NULL OR expires_at > now())
            ORDER BY issue_type
        """),
                params,
            )
        )
        .scalars()
        .all()
    )
    return IntakeHistory(
        vehicle=IntakeVehicle.model_validate(dict(vehicles[0])),
        orders=[
            WorkOrderItem.model_validate(
                {**row, "issue_type": normalize_issue_type(row["issue_type"])}
            )
            for row in orders
        ],
        claims=[IntakeClaim.model_validate(dict(row)) for row in claims],
        my_requests=[IntakeRequest.model_validate(dict(row)) for row in requests],
        pending_issue_types=sorted({normalize_issue_type(kind) for kind in pending if kind}),
    )


async def reject_duplicate_work_order(
    session: AsyncSession,
    *,
    vin: str,
    issue_type: str,
    description: str,
    check_pending: bool,
) -> None:
    """Reject the same unresolved incident while the caller holds the vehicle lock."""
    canonical = normalize_issue_type(issue_type)
    issue_types = [canonical] + [
        alias for alias, target in _ISSUE_ALIASES.items() if target == canonical
    ]
    params = {"vin": vin, "issue_types": issue_types, "description": description}
    order = (
        await session.execute(
            text("""
        SELECT order_no FROM public.after_sales_work_orders
        WHERE upper(vin) = :vin AND issue_type = ANY(CAST(:issue_types AS text[]))
          AND status IN ('open', 'in_progress')
          AND lower(btrim(description)) = lower(btrim(:description))
        LIMIT 1
    """),
            params,
        )
    ).scalar_one_or_none()
    if order is not None:
        raise AppError(
            status_code=409,
            code="WORK_ORDER_DUPLICATE",
            message="This issue already has an active work order",
            details={"order_no": order},
        )
    if not check_pending:
        return
    exists = (
        await session.execute(
            text("""
        SELECT EXISTS (
            SELECT 1 FROM public.agent_tool_approvals
            WHERE tool_name = 'create_after_sales_work_order' AND status = 'pending_approval'
              AND upper(arguments_json->>'vin') = :vin
              AND arguments_json->>'issue_type' = ANY(CAST(:issue_types AS text[]))
              AND lower(btrim(arguments_json->>'description')) = lower(btrim(:description))
              AND (expires_at IS NULL OR expires_at > now())
        )
    """),
            params,
        )
    ).scalar_one()
    if exists:
        raise AppError(
            status_code=409,
            code="WORK_ORDER_DUPLICATE",
            message="This issue is already awaiting approval",
        )
