"""Project-scoped vehicle disposition and source coverage endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.access.dependencies import require_project_permission
from app.access.permissions import (
    PERM_PROJECT_DISPOSITION_BATCH_CONFIRM,
    PERM_PROJECT_DISPOSITION_READ,
)
from app.access.service import VerifiedContext
from app.analytics.disposition import (
    ActiveVehicleStatus,
    DispositionBatch,
    DispositionBatchInput,
    DispositionCandidates,
    DispositionDeal,
    DispositionEvidence,
    VehicleVin,
    confirm_batch,
    get_deal,
    get_evidence,
    list_candidates,
)
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.schemas import ApiResult

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/vehicles",
    tags=["vehicle-disposition"],
)
DispositionReader = Annotated[
    VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DISPOSITION_READ))
]


def _scope(request: Request, ctx: VerifiedContext) -> ScopedUnitOfWork:
    return ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
    )


@router.get("/disposition-candidates", response_model=ApiResult[DispositionCandidates])
async def disposition_candidates(
    request: Request,
    ctx: DispositionReader,
    region: Annotated[str | None, Query(max_length=64)] = None,
    status: ActiveVehicleStatus | None = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[DispositionCandidates]:
    async with _scope(request, ctx) as uow:
        data = await list_candidates(
            uow.session, region=region, status=status, search=search, offset=offset, limit=limit
        )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/auction-deals/{deal_no}", response_model=ApiResult[DispositionDeal])
async def auction_deal(
    request: Request,
    ctx: DispositionReader,
    deal_no: str,
) -> ApiResult[DispositionDeal]:
    async with _scope(request, ctx) as uow:
        data = await get_deal(uow.session, deal_no)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get("/{vin}/disposition-evidence", response_model=ApiResult[DispositionEvidence])
async def disposition_evidence(
    request: Request,
    ctx: DispositionReader,
    vin: VehicleVin,
) -> ApiResult[DispositionEvidence]:
    async with _scope(request, ctx) as uow:
        data = await get_evidence(uow.session, vin)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.put("/disposition-batch", response_model=ApiResult[DispositionBatch])
async def confirm_disposition_batch(
    request: Request,
    body: DispositionBatchInput,
    ctx: Annotated[
        VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DISPOSITION_BATCH_CONFIRM))
    ],
) -> ApiResult[DispositionBatch]:
    assert ctx.tenant_id is not None and ctx.project_id is not None
    async with _scope(request, ctx) as uow:
        data = await confirm_batch(
            uow.session,
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
            actor_id=ctx.user_id,
            body=body,
            request_id=request.state.request_id,
        )
    return ApiResult(data=data, request_id=request.state.request_id)
