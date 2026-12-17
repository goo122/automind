"""After-sales intake for operators with the work-order permission."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.access.dependencies import require_project_permission
from app.access.permissions import (
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_DISPOSITION_READ,
    PERM_PROJECT_KB_READ,
)
from app.access.service import VerifiedContext
from app.agent.after_sales import (
    ClaimFilters,
    ClaimPage,
    IntakeHistory,
    get_intake_history,
    list_claims,
)
from app.agent.claim_policy import PolicyResult, match_policies
from app.agent.claim_review import Advice, Assessment, Decision, Review, assess, decide
from app.agent.schemas import ApprovalSubmission, WorkOrderRequest
from app.agent.service import AgentService
from app.analytics.disposition import VehicleVin
from app.api.v1.agent import get_agent_service
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/after-sales", tags=["after-sales"]
)
IntakeOperator = Annotated[
    VerifiedContext, Depends(require_project_permission(PERM_PROJECT_AGENT_WORK_ORDER_CREATE))
]


@router.get("/claims")
async def get_claims(
    request: Request, ctx: IntakeOperator, filters: Annotated[ClaimFilters, Query()]
) -> ApiResult[ClaimPage]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        data = await list_claims(uow.session, filters)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/claims/{claim_no}/assessment")
async def get_assessment(
    request: Request, ctx: IntakeOperator, claim_no: str
) -> ApiResult[Assessment]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        data = await assess(uow.session, claim_no)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/claims/{claim_no}/advice")
async def get_advice(
    request: Request,
    ctx: IntakeOperator,
    claim_no: str,
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[Advice]:
    if PERM_PROJECT_KB_READ not in ctx.permissions:
        raise AppError(
            status_code=403, code="ACTION_FORBIDDEN", message="Knowledge access required"
        )
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        data = await assess(uow.session, claim_no)
    advice = await service.claim_advice(ctx, data, request.state.request_id)
    return ApiResult(data=advice, request_id=request.state.request_id)


@router.post("/claims/{claim_no}/reviews")
async def submit_review(
    request: Request,
    ctx: IntakeOperator,
    claim_no: str,
    body: Decision,
    key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"\S")
    ],
) -> ApiResult[Review]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        review = await decide(uow.session, ctx, claim_no, body, key, request.state.request_id)
    return ApiResult(data=review, request_id=request.state.request_id)


@router.get("/claims/{claim_no}/policies")
async def get_claim_policies(
    request: Request,
    ctx: IntakeOperator,
    claim_no: str,
    region: Annotated[str, Query(min_length=1, max_length=64, pattern=r"\S")],
    business_date: date | None = None,
) -> ApiResult[PolicyResult]:
    if PERM_PROJECT_KB_READ not in ctx.permissions:
        raise AppError(
            status_code=403, code="ACTION_FORBIDDEN", message="Knowledge access required"
        )
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        data = await match_policies(uow.session, claim_no, region.strip(), business_date)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/vehicles/{vin}", response_model=ApiResult[IntakeHistory])
async def get_vehicle_intake_history(
    request: Request,
    ctx: IntakeOperator,
    vin: VehicleVin,
    reference_type: Literal["vin", "order", "deal"] = "vin",
) -> ApiResult[IntakeHistory]:
    if reference_type == "deal" and PERM_PROJECT_DISPOSITION_READ not in ctx.permissions:
        raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="缺少成交查询权限")
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    ) as uow:
        data = await get_intake_history(uow.session, vin, ctx.user_id, reference_type)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post(
    "/work-orders",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[ApprovalSubmission],
    responses={
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def submit_intake_work_order(
    request: Request,
    body: WorkOrderRequest,
    ctx: IntakeOperator,
    service: Annotated[AgentService, Depends(get_agent_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)] = None,
) -> ApiResult[ApprovalSubmission]:
    assert ctx.tenant_id is not None and ctx.project_id is not None
    if not idempotency_key or not idempotency_key.strip():
        raise AppError(
            status_code=428, code="IDEMPOTENCY_KEY_REQUIRED", message="Idempotency-Key is required"
        )
    data = await service.request_work_order(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        body=body,
        idempotency_key=idempotency_key.strip(),
        request_id=request.state.request_id,
    )
    return ApiResult(data=data, request_id=request.state.request_id)
