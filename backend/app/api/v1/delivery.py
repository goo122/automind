"""Delivery tracking, one record per completed auction."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text

from app.access.dependencies import require_project_permission
from app.access.permissions import PERM_PROJECT_DELIVERY
from app.access.service import VerifiedContext
from app.agent.schemas import DispositionPolicyEvidence
from app.analytics.disposition import BEIJING
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiResult

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/delivery", tags=["delivery"]
)
Manager = Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DELIVERY))]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
DeliveryFilter = Literal[
    "all", "untracked", "overdue", "today", "missing", "unpaid", "ready", "finished"
]


class Material(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    status: Literal["pending", "missing", "verified"]
    reference: Reference


class DeliveryUpdate(BaseModel):
    revision: int = Field(ge=0)
    vin: str
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    paid: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    payment_ref: Reference
    due_date: date
    materials: list[Material] = Field(min_length=1, max_length=30)
    finish: bool

    @model_validator(mode="after")
    def check_evidence(self) -> "DeliveryUpdate":
        if self.paid > self.amount or (self.paid and not self.payment_ref):
            raise ValueError("Check amount and payment reference")
        if len({m.name.casefold() for m in self.materials}) != len(self.materials):
            raise ValueError("Duplicate material")
        if any(m.status == "verified" and not m.reference for m in self.materials):
            raise ValueError("Verified materials need references")
        if self.finish and (
            self.paid != self.amount or any(m.status != "verified" for m in self.materials)
        ):
            raise ValueError("Outstanding payment or documents")
        return self


class DeliveryItem(BaseModel):
    id: UUID
    deal_no: str
    vin: str
    vehicle: str
    deal_date: date
    delivery_days: int | None
    amount: Decimal | None
    paid: Decimal | None
    payment_ref: str | None
    due_date: date | None
    owner_name: str | None
    materials: list[Material]
    revision: int
    finished_at: datetime | None
    stage: Literal["untracked", "unpaid", "documents", "ready", "finished"]
    overdue: bool


class DeliveryList(BaseModel):
    today: date
    items: list[DeliveryItem]
    has_more: bool
    policies: list[DispositionPolicyEvidence]


def scoped(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    return ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    )


@router.get("")
async def list_delivery(
    request: Request,
    ctx: Manager,
    view: DeliveryFilter = "all",
    search: Annotated[str, Query(max_length=100)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApiResult[DeliveryList]:
    today = datetime.now(BEIJING).date()
    async with scoped(request, ctx) as uow:
        rows = (
            (
                await uow.session.execute(
                    text("""
            WITH ledger AS (
                SELECT d.id, d.deal_no, d.vin, concat_ws(' ',d.brand,d.model_name) AS vehicle,
                    d.deal_date,d.delivery_days,d.final_price_yuan AS amount,
                    r.paid,r.payment_ref,r.due_date,r.owner_name,r.finished_at,
                    COALESCE(r.revision,0) AS revision, COALESCE(r.materials,'[]') AS materials,
                    r.missing_count, r.finished_at IS NULL AND
                    COALESCE(r.due_date < :today,false) AS overdue,
                    CASE WHEN r.deal_id IS NULL THEN 'untracked'
                         WHEN r.finished_at IS NOT NULL THEN 'finished'
                         WHEN r.paid IS DISTINCT FROM d.final_price_yuan THEN 'unpaid'
                         WHEN r.missing_count > 0 THEN 'documents'
                         ELSE 'ready' END AS stage
                FROM public.analytics_auction_deals d
                LEFT JOIN public.delivery_records r ON r.deal_id=d.id
                WHERE d.deal_status='completed'
                  AND strpos(lower(concat_ws(' ',d.deal_no,d.vin,r.owner_name)),:search)>0
            )
            SELECT * FROM ledger WHERE :view = 'all' OR stage=:view
                OR (:view='overdue' AND overdue)
                OR (:view='today' AND due_date=:today AND finished_at IS NULL)
                OR (:view='missing' AND missing_count>0 AND finished_at IS NULL)
            ORDER BY overdue DESC, finished_at IS NOT NULL, due_date, deal_date DESC, id
            LIMIT 31 OFFSET :offset
        """),
                    {
                        "today": today,
                        "view": view,
                        "search": search.strip().lower(),
                        "offset": offset,
                    },
                )
            )
            .mappings()
            .all()
        )
        policies = (
            (
                await uow.session.execute(
                    text("""
            SELECT DISTINCT ON (d.id,c.chunk_index) d.id AS document_id,v.id AS version_id,
                c.id AS chunk_id, v.version_no,
                v.display_name || CASE WHEN c.page_start IS NULL THEN ''
                    ELSE ' · 第' || c.page_start || '页' END AS display_name
            FROM public.documents d JOIN public.document_versions v ON v.id=d.published_version_id
            JOIN public.document_chunks c ON c.version_id=v.id
            WHERE d.status='active' AND v.status='published'
              AND (d.title LIKE '%交割手册%' OR d.title LIKE '%过户材料清单%')
              AND c.content ~ '付款|支付|面签|核验|必备材料|过户材料|工作日|自然日'
              AND (v.effective_from IS NULL OR v.effective_from<=now())
              AND (v.effective_to IS NULL OR v.effective_to>=now())
            ORDER BY d.id,c.chunk_index,c.created_at DESC LIMIT 10
        """)
                )
            )
            .mappings()
            .all()
        )
    data = DeliveryList(
        today=today,
        items=[DeliveryItem.model_validate(dict(r)) for r in rows[:30]],
        has_more=len(rows) > 30,
        policies=[DispositionPolicyEvidence.model_validate(dict(p)) for p in policies],
    )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.put("/{deal_id}")
async def update_delivery(
    request: Request, ctx: Manager, deal_id: UUID, body: DeliveryUpdate
) -> ApiResult[int]:
    async with scoped(request, ctx) as uow:
        params = {
            "id": deal_id,
            "tenant": ctx.tenant_id,
            "project": ctx.project_id,
            "actor": ctx.user_id,
            "name": ctx.username,
            "request": request.state.request_id,
            "payload": body.model_dump_json(),
            "paid": body.paid,
            "ref": body.payment_ref,
            "due": body.due_date,
            "finish": body.finish,
            "missing": sum(m.status != "verified" for m in body.materials),
        }
        deal = (
            (
                await uow.session.execute(
                    text("""
            SELECT vin,deal_date,final_price_yuan FROM public.analytics_auction_deals
            WHERE id=:id AND deal_status='completed' FOR UPDATE
        """),
                    params,
                )
            )
            .mappings()
            .first()
        )
        if not deal:
            raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Deal unavailable")
        record = (
            (
                await uow.session.execute(
                    text("""
            SELECT revision,finished_at,materials FROM public.delivery_records WHERE deal_id=:id
        """),
                    params,
                )
            )
            .mappings()
            .first()
        )
        if (
            body.vin != deal["vin"]
            or body.amount != deal["final_price_yuan"]
            or body.revision != (record["revision"] if record else 0)
            or (record and record["finished_at"])
        ):
            raise AppError(status_code=409, code="DELIVERY_CHANGED", message="Reload delivery")
        if body.due_date < deal["deal_date"]:
            raise AppError(status_code=422, code="DELIVERY_DATE", message="Invalid due date")
        if record and not {m["name"] for m in record["materials"]}.issubset(
            {m.name for m in body.materials}
        ):
            raise AppError(status_code=422, code="DELIVERY_MATERIALS", message="Required materials")
        revision = (
            await uow.session.execute(
                text("""
            INSERT INTO public.delivery_records AS r
              (deal_id,tenant_id,project_id,owner_id,owner_name,due_date,paid,payment_ref,
               materials,missing_count,finished_at,revision)
            VALUES (:id,:tenant,:project,:actor,:name,:due,:paid,:ref,
                CAST(:payload AS jsonb)->'materials',:missing,CASE WHEN :finish THEN now() END,1)
            ON CONFLICT (deal_id) DO UPDATE SET due_date=excluded.due_date,
                paid=excluded.paid,payment_ref=excluded.payment_ref,materials=excluded.materials,
                missing_count=excluded.missing_count,finished_at=excluded.finished_at,
                revision=r.revision+1
            RETURNING revision
        """),
                params,
            )
        ).scalar_one()
        await uow.session.execute(
            text("""
            INSERT INTO public.audit_events (tenant_id,project_id,actor_id,action,resource_type,
                resource_id,result,request_id,metadata_json)
            VALUES (:tenant,:project,:actor,'delivery.updated','auction_deal',:id,'succeeded',
                :request,jsonb_build_object('revision',CAST(:revision AS int),
                'paid',CAST(:paid AS numeric),'due_date',CAST(:due AS date),
                'finished',CAST(:finish AS boolean),'outstanding_materials',CAST(:missing AS int)))
        """),
            {**params, "revision": revision},
        )
    return ApiResult(data=revision, request_id=request.state.request_id)
