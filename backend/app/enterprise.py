"""Version 1 of the project-scoped enterprise exchange contract."""

import json
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext
from app.core.errors import AppError

Code = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_.:-]+$")]
Vin = Annotated[str, Field(pattern="^[A-HJ-NPR-Z0-9]{17}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
FollowStatus = Literal["new", "contacted", "closed"]
Sequence = Annotated[int, Field(ge=1, le=9007199254740991, strict=True)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Car(Strict):
    brand: str = Field(min_length=1, max_length=64)
    model_name: str = Field(min_length=1, max_length=120)
    fuel_type: Literal["ice", "ev", "phev"]
    region: str = Field(min_length=1, max_length=64)
    reserve_price_yuan: Money = Field(gt=0)


class Vehicle(Car):
    stream: Literal["dms.vehicle"]
    external_id: Vin
    model_year: int = Field(ge=1886, le=2100)
    mileage_km: int = Field(ge=0, le=10000000)
    condition_grade: Literal["A", "B", "C", "D"]
    battery_soh: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)
    inventory_days: int = Field(ge=0, le=100000)
    status: Literal["in_stock", "in_auction", "sold", "withdrawn"]


class Deal(Car):
    stream: Literal["auction.result"]
    external_id: Code
    vin: Vin
    deal_date: date
    deal_status: Literal["completed", "unsold", "cancelled"]
    final_price_yuan: Money | None = None

    @model_validator(mode="after")
    def valid_amount(self) -> "Deal":
        if self.final_price_yuan == 0 or (self.deal_status == "completed") != (
            self.final_price_yuan is not None
        ):
            raise ValueError("成交必须有正金额，流拍和取消不填成交价")
        return self


class Sale(Strict):
    stream: Literal["dms.sale"]
    external_id: Code
    vin: Vin
    amount_yuan: Money
    order_date: date
    status: Literal["pending", "paid", "cancelled", "delivered"]


class FollowUp(Strict):
    stream: Literal["crm.followup"]
    external_id: Code
    customer_ref: Code
    next_contact: date | None
    status: FollowStatus
    receipt: UUID | None = None


class Ledger(Strict):
    stream: Literal["erp.finance", "erp.settlement", "erp.purchase"]
    external_id: Code
    order_ref: Code
    amount_yuan: Money
    booked_on: date
    status: Literal["pending", "posted", "reversed"]


class Service(Strict):
    stream: Literal["service.repair", "service.order"]
    external_id: Code
    vin: Vin
    category: Code
    opened_on: date
    status: Literal["open", "working", "closed", "cancelled"]
    amount_yuan: Money


class Claim(Strict):
    stream: Literal["warranty.claim"]
    external_id: Code
    vin: Vin
    model_name: str = Field(min_length=1, max_length=120)
    claim_category: Literal[
        "battery_three_electric", "engine_transmission", "structural_refund", "general_warranty"
    ]
    claim_amount_yuan: Money
    status: Literal["open", "approved", "settled", "rejected"]
    reported_at: date


class Member(Strict):
    stream: Literal["directory.member"]
    external_id: Code
    organization: Code
    user_id: UUID
    role: Literal["project_admin", "analyst", "operator", "auditor"]
    active: bool = Field(strict=True)


Entry = Annotated[
    Vehicle | Deal | Sale | FollowUp | Ledger | Service | Claim | Member,
    Field(discriminator="stream"),
]
ENTRY = TypeAdapter(Entry)


class Batch(Strict):
    version: Literal["1"]
    first: Sequence
    rows: list[Entry] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def one_stream(self) -> "Batch":
        if len({r.stream for r in self.rows}) != 1:
            raise ValueError("每批仅允许一个数据流")
        return self


class SyncResult(BaseModel):
    cursor: int
    applied: int
    repeated: int


class WriteRequest(Strict):
    id: UUID
    external_id: Code
    expected: Sequence
    target: FollowStatus


class WriteState(WriteRequest):
    model_config = ConfigDict(extra="ignore")
    state: Literal["pending", "failed", "conflict", "confirmed"]
    attempts: int
    reason: str
    updated_at: datetime


class Receipt(Strict):
    attempt: Sequence
    error: Code


class Record(BaseModel):
    seq: int
    row: Entry
    actor: UUID
    received_at: datetime
    matched: bool


class Overview(BaseModel):
    cursors: dict[str, int]
    rows: list[Record]
    writes: list[WriteState]


class Dispatch(BaseModel):
    organization: str
    external_id: str
    tasks: list[str]
    approvals: list[str]
    reports: list[UUID]


class Balance(BaseModel):
    cursor: int
    count: int
    digest: str
    differences: list[str]


def conflict(reason: str) -> AppError:
    return AppError(status_code=409, code="SYNC_CONFLICT", message=reason)


async def lock(session: AsyncSession) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(14,hashtext(current_setting('app.project_id')))")
    )


async def latest(session: AsyncSession, stream: str, key: str) -> Record | None:
    row = (
        await session.execute(
            text("""
        SELECT seq,payload,actor,received_at FROM public.enterprise_events
        WHERE stream=:stream AND external_id=:key ORDER BY seq DESC LIMIT 1
    """),
            {"stream": stream, "key": key},
        )
    ).first()
    return (
        Record(
            seq=row.seq, row=row.payload, actor=row.actor, received_at=row.received_at, matched=True
        )
        if row
        else None
    )


# Only the three typed business models below can write the existing analytics tables.
TARGETS = {
    Vehicle: ("analytics_vehicle_inventory", "vin"),
    Deal: ("analytics_auction_deals", "deal_no"),
    Claim: ("analytics_warranty_claims", "claim_no"),
}


async def matches(session: AsyncSession, item: Entry, *, for_update: bool = False) -> bool:
    if isinstance(item, Member):
        if not item.active:
            return True
        return bool(
            await session.scalar(
                text("""
            SELECT 1 FROM public.project_memberships
            WHERE tenant_id=current_setting('app.tenant_id')::uuid
              AND project_id=current_setting('app.project_id')::uuid
              AND user_id=:uid AND status='active' AND role=:role
        """),
                {"uid": item.user_id, "role": item.role},
            )
        )
    if not isinstance(item, (Vehicle, Deal, Claim)):
        return True
    table, key = TARGETS[type(item)]
    fields = item.model_dump(exclude={"stream", "external_id"})
    sql = f"SELECT {','.join(fields)} FROM public.{table} WHERE {key}=:key"
    current = (
        (
            await session.execute(
                text(sql + (" FOR UPDATE" if for_update else "")), {"key": item.external_id}
            )
        )
        .mappings()
        .first()
    )
    return current is not None and dict(current) == fields


async def project(session: AsyncSession, item: Entry, prior: Record | None) -> None:
    if isinstance(item, Member) and item.active:
        if not await matches(session, item):
            raise conflict("映射必须与当前业务线有效成员及角色一致。")
        if await session.scalar(
            text("""
            SELECT 1 FROM (
                SELECT DISTINCT ON(external_id) external_id,payload FROM public.enterprise_events
                WHERE stream='directory.member' ORDER BY external_id,seq DESC
            ) m WHERE external_id<>:key AND payload->>'user_id'=:uid AND payload->>'active'='true'
        """),
            {"key": item.external_id, "uid": str(item.user_id)},
        ):
            raise conflict("当前账号已有生效映射。")
    if not isinstance(item, (Vehicle, Deal, Claim)):
        return
    table, key = TARGETS[type(item)]
    fields = item.model_dump(exclude={"stream", "external_id"})
    values = {**fields, "key": item.external_id}
    if prior:
        if not await matches(session, prior.row, for_update=True):
            raise conflict("业务表与上次同步不一致，请对账后处理。")
        if (
            isinstance(item, (Claim, Deal))
            and isinstance(prior.row, (Claim, Deal))
            and item.vin != prior.row.vin
        ):
            raise conflict("同一业务单不可改绑车辆。")
        assignments = ",".join(f"{k}=:{k}" for k in fields)
        if isinstance(item, Vehicle):
            assignments += ",updated_at=now()"
        await session.execute(
            text(f"UPDATE public.{table} SET {assignments} WHERE {key}=:key"), values
        )
    else:
        inserted = await session.scalar(
            text(f"""
            INSERT INTO public.{table} (tenant_id,project_id,{key},{",".join(fields)})
            VALUES (current_setting('app.tenant_id')::uuid,current_setting('app.project_id')::uuid,
                    :key,{",".join(":" + k for k in fields)})
            ON CONFLICT DO NOTHING RETURNING id
        """),
            values,
        )
        if not inserted:
            raise conflict("本地已有同编号记录，禁止覆盖非接入台账管理的单据。")


async def sync(session: AsyncSession, ctx: VerifiedContext, batch: Batch) -> SyncResult:
    await lock(session)
    stream = batch.rows[0].stream
    cursor = int(
        await session.scalar(
            text("""
        SELECT coalesce(max(seq),0) FROM public.enterprise_events WHERE stream=:s
    """),
            {"s": stream},
        )
        or 0
    )
    repeated = 0
    for seq, item in enumerate(batch.rows, batch.first):
        params = {
            "tid": ctx.tenant_id,
            "pid": ctx.project_id,
            "actor": ctx.user_id,
            "s": stream,
            "seq": seq,
            "key": item.external_id,
            "body": item.model_dump_json(),
        }
        if seq <= cursor:
            if not await session.scalar(
                text("""
                SELECT payload=CAST(:body AS jsonb) FROM public.enterprise_events
                WHERE stream=:s AND seq=:seq
            """),
                params,
            ):
                raise conflict(f"序号 {seq} 内容与原记录冲突。")
            repeated += 1
            continue
        if seq != cursor + 1:
            raise conflict(f"数据不连续，请从序号 {cursor + 1} 继续。")
        prior = await latest(session, stream, item.external_id)
        if isinstance(item, FollowUp):
            if (
                prior
                and isinstance(prior.row, FollowUp)
                and prior.row.customer_ref != item.customer_ref
            ):
                raise conflict("不可改绑跟进对象。")
            if item.receipt and not await session.scalar(
                text("""
                SELECT 1 FROM public.crm_outbox WHERE id=:id AND expected=:expected
                AND external_id=:key AND target=:target AND state IN ('pending','failed')
            """),
                {
                    "id": item.receipt,
                    "key": item.external_id,
                    "target": item.status,
                    "expected": prior.seq if prior else None,
                },
            ):
                raise conflict("回执与待回写的编号、版本或目标不符。")
        await project(session, item, prior)
        await session.execute(
            text("""
            INSERT INTO public.enterprise_events
                (tenant_id,project_id,actor,stream,seq,external_id,payload)
            VALUES (:tid,:pid,:actor,:s,:seq,:key,CAST(:body AS jsonb))
        """),
            params,
        )
        if isinstance(item, FollowUp):
            await session.execute(
                text("""
                UPDATE public.crm_outbox SET updated_at=clock_timestamp(),
                    state=CASE WHEN id=:receipt THEN 'confirmed' ELSE 'conflict' END,
                    reason=CASE WHEN id=:receipt THEN '' ELSE 'SOURCE_CHANGED' END
                WHERE external_id=:key AND state IN ('pending','failed')
            """),
                {**params, "receipt": item.receipt},
            )
        cursor = seq
    return SyncResult(cursor=cursor, applied=len(batch.rows) - repeated, repeated=repeated)


async def balance(session: AsyncSession, stream: str) -> Balance:
    rows = (
        await session.execute(
            text("""
        SELECT DISTINCT ON(external_id COLLATE "C") external_id,seq,payload
        FROM public.enterprise_events
        WHERE stream=:s ORDER BY external_id COLLATE "C",seq DESC
    """),
            {"s": stream},
        )
    ).all()
    digest = sha256()
    differences = []
    for row in rows:
        encoded = json.dumps(row.payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest.update((encoded + "\n").encode())
        if not await matches(session, ENTRY.validate_python(row.payload)):
            differences.append(row.external_id)
    return Balance(
        cursor=max((r.seq for r in rows), default=0),
        count=len(rows),
        digest=digest.hexdigest(),
        differences=differences,
    )
