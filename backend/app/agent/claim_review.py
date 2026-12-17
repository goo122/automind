"""Project-scoped claim checks, human decisions and immutable review history."""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.permissions import PERM_PROJECT_CLAIM_REVIEW, PERM_PROJECT_KB_READ
from app.access.service import VerifiedContext
from app.agent.after_sales import ClaimCase
from app.agent.claim_policy import match_policies
from app.core.errors import AppError


class Citation(BaseModel):
    region: str = Field(min_length=1, max_length=64, pattern=r"\S")
    business_date: date
    chunk_id: UUID
    materials: dict[str, Literal["verified", "missing", "pending"]]
    confirmed: Literal[True]


class Decision(BaseModel):
    revision: int = Field(ge=0)
    action: Literal["approve", "reject", "return", "resubmit"]
    note: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    citation: Citation | None = None
    claim: ClaimCase


class Source(BaseModel):
    document_id: UUID
    version_id: UUID
    version_no: int
    display_name: str
    review: list[str]


class Review(BaseModel):
    revision: int
    actor_id: UUID
    actor_name: str
    created_at: datetime
    request_id: str
    from_stage: str
    to_stage: str
    payload: Decision
    source: Source | None


class Comparison(BaseModel):
    count: int
    low: Decimal | None
    median: Decimal | None
    high: Decimal | None
    difference: Decimal | None


class Assessment(BaseModel):
    claim: ClaimCase
    duplicates: list[ClaimCase]
    comparison: Comparison
    reviews: list[Review]


class Advice(BaseModel):
    suggestions: list[str]
    model: str | None


async def assess(session: AsyncSession, number: str) -> Assessment:
    claim = (
        (
            await session.execute(
                text("""
        SELECT id, claim_no, vin, model_name, claim_category, claim_amount_yuan, status, reported_at
        FROM public.analytics_warranty_claims WHERE claim_no = :number
    """),
                {"number": number},
            )
        )
        .mappings()
        .one_or_none()
    )
    if not claim:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Claim not found")
    reviews = (
        (
            await session.execute(
                text("""
        SELECT * FROM public.claim_reviews WHERE claim_id = :id ORDER BY revision DESC
    """),
                {"id": claim["id"]},
            )
        )
        .mappings()
        .all()
    )
    stage = reviews[0]["to_stage"] if reviews and claim["status"] == "open" else claim["status"]
    params = dict(claim)
    duplicates = await session.execute(
        text("""
        SELECT claim_no, vin, model_name, claim_category, claim_amount_yuan, status, reported_at,
               CASE WHEN status = 'open' THEN coalesce((
                   SELECT to_stage FROM public.claim_reviews WHERE claim_id = w.id
                   ORDER BY revision DESC LIMIT 1
               ), 'open') ELSE status END AS stage
        FROM public.analytics_warranty_claims w
        WHERE id <> :id AND upper(vin) = upper(:vin) AND claim_category = :claim_category
          AND reported_at BETWEEN CAST(:reported_at AS date) - 30
                              AND CAST(:reported_at AS date) + 30
        ORDER BY reported_at DESC, claim_no
    """),
        params,
    )
    sample = (
        (
            await session.execute(
                text("""
        SELECT count(*) AS count, min(claim_amount_yuan) AS low, max(claim_amount_yuan) AS high,
               round(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY claim_amount_yuan)
                     AS numeric), 2) AS median
        FROM public.analytics_warranty_claims
        WHERE id <> :id AND claim_category = :claim_category AND reported_at <= :reported_at
          AND status IN ('approved','settled')
    """),
                params,
            )
        )
        .mappings()
        .one()
    )
    enough = sample["count"] >= 5
    return Assessment(
        claim=ClaimCase(**claim, stage=stage),
        duplicates=[ClaimCase(**r) for r in duplicates.mappings()],
        comparison=Comparison(
            count=sample["count"],
            low=sample["low"] if enough else None,
            median=sample["median"] if enough else None,
            high=sample["high"] if enough else None,
            difference=claim["claim_amount_yuan"] - sample["median"] if enough else None,
        ),
        reviews=[Review(**r) for r in reviews],
    )


async def verify_source(session: AsyncSession, number: str, body: Decision) -> Source | None:
    ref = body.citation
    if ref is None:
        if body.action in ("approve", "reject"):
            raise AppError(status_code=422, code="CLAIM_POLICY_REQUIRED", message="请确认适用条款")
        return None
    # Keep publication and active index pointers stable until the decision commits.
    await session.execute(
        text("""
            SELECT d.id FROM public.document_chunks c
            JOIN public.documents d ON d.id = c.document_id
            JOIN public.knowledge_bases kb ON kb.id = d.kb_id
            WHERE c.id = :chunk FOR SHARE OF d, kb
        """),
        {"chunk": ref.chunk_id},
    )
    policies = await match_policies(session, number, ref.region.strip(), ref.business_date)
    clause = next((c for c in policies.clauses if c.chunk_id == ref.chunk_id), None)
    if not clause or set(ref.materials) != set(clause.required_materials):
        raise AppError(status_code=409, code="SOURCE_CHANGED", message="政策已变更，请重新匹配")
    if body.action == "approve" and any(v != "verified" for v in ref.materials.values()):
        raise AppError(
            status_code=422, code="CLAIM_MATERIALS_PENDING", message="须先核验全部必需材料"
        )
    return Source.model_validate(clause, from_attributes=True)


async def decide(
    session: AsyncSession,
    ctx: VerifiedContext,
    number: str,
    body: Decision,
    key: str,
    request_id: str,
) -> Review:
    if PERM_PROJECT_KB_READ not in ctx.permissions or (
        body.action != "resubmit" and PERM_PROJECT_CLAIM_REVIEW not in ctx.permissions
    ):
        raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="无理赔审核权限")
    claim = (
        (
            await session.execute(
                text("""
        SELECT id, claim_no, vin, model_name, claim_category, claim_amount_yuan, status, reported_at
        FROM public.analytics_warranty_claims WHERE claim_no = :number FOR UPDATE
    """),
                {"number": number},
            )
        )
        .mappings()
        .one_or_none()
    )
    if not claim:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Claim not found")
    params = {"id": claim["id"], "key": key}
    replay = (
        (
            await session.execute(
                text("""
        SELECT * FROM public.claim_reviews WHERE claim_id = :id AND submission_key = :key
    """),
                params,
            )
        )
        .mappings()
        .one_or_none()
    )
    if replay:
        previous = Review(**replay)
        if previous.actor_id == ctx.user_id and previous.payload == body:
            return previous
        raise AppError(status_code=409, code="IDEMPOTENCY_CONFLICT", message="提交标识已使用")
    last = (
        (
            await session.execute(
                text("""
        SELECT revision, to_stage, actor_id FROM public.claim_reviews WHERE claim_id = :id
        ORDER BY revision DESC LIMIT 1
    """),
                params,
            )
        )
        .mappings()
        .one_or_none()
    )
    stage = last["to_stage"] if last else "open"
    if (
        stage == "recheck"
        and body.action in ("approve", "reject")
        and last is not None
        and last["actor_id"] == ctx.user_id
    ):
        raise AppError(
            status_code=403, code="ACTION_FORBIDDEN", message="补件提交人与复核审批人不能为同一人"
        )
    if (
        claim["status"] != "open"
        or body.revision != (last["revision"] if last else 0)
        or body.claim != ClaimCase(**claim, stage=stage)
        or (stage == "pending_materials") != (body.action == "resubmit")
        or stage not in ("open", "pending_materials", "recheck")
    ):
        raise AppError(status_code=409, code="CLAIM_CHANGED", message="案件状态已变更，请刷新")
    source = await verify_source(session, number, body)
    target = {
        "approve": "approved",
        "reject": "rejected",
        "return": "pending_materials",
        "resubmit": "recheck",
    }[body.action]
    if target in ("approved", "rejected"):
        await session.execute(
            text("""
            UPDATE public.analytics_warranty_claims SET status = :target WHERE id = :id
        """),
            {"id": claim["id"], "target": target},
        )
    record = await session.execute(
        text("""
        INSERT INTO public.claim_reviews (tenant_id, project_id, claim_id, revision,
            actor_id, actor_name, request_id, submission_key, from_stage, to_stage, payload, source)
        VALUES (:tenant, :project, :id, :revision, :actor, :name, :request, :key,
            :stage, :target, CAST(:payload AS jsonb), CAST(:source AS jsonb)) RETURNING *
    """),
        {
            **params,
            "tenant": ctx.tenant_id,
            "project": ctx.project_id,
            "revision": body.revision + 1,
            "actor": ctx.user_id,
            "name": ctx.username,
            "request": request_id,
            "stage": stage,
            "target": target,
            "payload": body.model_dump_json(),
            "source": source.model_dump_json() if source else None,
        },
    )
    created = Review(**record.mappings().one())
    await session.execute(
        text("""
            INSERT INTO public.audit_events (
                tenant_id, project_id, actor_id, action,
                resource_type, resource_id, result, request_id, metadata_json
            ) VALUES (
                :tid, :pid, :actor_id, :action,
                'warranty_claim', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
            )
        """),
        {
            "tid": ctx.tenant_id,
            "pid": ctx.project_id,
            "actor_id": ctx.user_id,
            "action": f"claim.{body.action}",
            "rid": claim["id"],
            "req_id": request_id,
            "meta": json.dumps(
                {
                    "claim_no": number,
                    "revision": created.revision,
                    "from_stage": stage,
                    "to_stage": target,
                }
            ),
        },
    )
    return created
