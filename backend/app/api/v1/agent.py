"""Controlled enterprise agent & human approval REST endpoints."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy import text

from app.access.dependencies import (
    get_access_service,
    require_any_project_permission,
    require_project_permission,
)
from app.access.permissions import (
    PERM_PROJECT_AGENT_APPROVAL_DECIDE,
    PERM_PROJECT_AGENT_PRICE_ADJUST,
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_DISPOSITION_READ,
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_QA_QUERY,
)
from app.access.service import VerifiedContext
from app.agent import goals
from app.agent.coordinator import BusinessPlan, coordinate
from app.agent.inventory_workflow import (
    InventoryAdvance,
    InventoryInput,
    InventoryRun,
    InventoryWorkflow,
)
from app.agent.planner import VehiclePlan
from app.agent.schemas import (
    AgentRunRequest,
    AgentRunResponse,
    ApprovalDecisionRequest,
    ApprovalItem,
    PriceAdjustmentRequest,
    PriceAdjustmentSubmission,
    ToolSpec,
    WorkOrderItem,
)
from app.agent.service import AgentService
from app.core.db import ScopedUnitOfWork, create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult, Page
from app.model_gateway.gateway import ModelGatewayService

router = APIRouter(
    prefix="/api/v1/tenants/{tenant_id}/projects/{project_id}/agent",
    tags=["agent"],
)


def get_agent_service(request: Request) -> AgentService:
    """Resolve or initialize AgentService from app state."""
    service: AgentService | None = getattr(request.app.state, "agent_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        access_service = get_access_service(request)
        gateway: ModelGatewayService | None = getattr(
            request.app.state, "model_gateway_service", None
        )
        if gateway is None:
            gateway = ModelGatewayService(
                session_factory=session_factory,
                settings=request.app.state.settings,
            )
            request.app.state.model_gateway_service = gateway
        service = AgentService(
            session_factory=session_factory,
            access_service=access_service,
            gateway=gateway,
        )
        request.app.state.agent_service = service
    return service


def inventory_workflow(
    request: Request,
    ctx: Annotated[
        VerifiedContext, Depends(require_project_permission(PERM_PROJECT_DISPOSITION_READ))
    ],
) -> InventoryWorkflow:
    return InventoryWorkflow(create_session_factory(request.app.state.db_engine), ctx)


Workflow = Annotated[InventoryWorkflow, Depends(inventory_workflow)]


@router.post("/inventory-runs")
async def start_inventory(
    request: Request, workflow: Workflow, body: InventoryInput
) -> ApiResult[InventoryRun]:
    return ApiResult(data=await workflow.start(body), request_id=request.state.request_id)


@router.get("/inventory-runs/{task}")
async def inventory_status(
    request: Request, workflow: Workflow, task: UUID
) -> ApiResult[InventoryRun]:
    return ApiResult(data=await workflow.load(task), request_id=request.state.request_id)


@router.post("/inventory-runs/{task}/advance")
async def advance_inventory(
    request: Request, workflow: Workflow, task: UUID, body: InventoryAdvance
) -> ApiResult[InventoryRun]:
    return ApiResult(data=await workflow.load(task, body), request_id=request.state.request_id)


@router.get(
    "/tools",
    response_model=ApiResult[list[ToolSpec]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_agent_tools(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[list[ToolSpec]]:
    """List registered enterprise automotive read and write agent tools."""
    _ = ctx
    request_id = getattr(request.state, "request_id", "-")
    return ApiResult(data=service.list_tools(), request_id=request_id)


GoalManager = Annotated[
    VerifiedContext, Depends(require_project_permission(PERM_PROJECT_MEMBER_MANAGE_REGULAR))
]


@router.post("/goals")
async def create_goal(
    request: Request, ctx: GoalManager, body: goals.GoalInput
) -> ApiResult[goals.InventoryGoal]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id, tenant_id=ctx.tenant_id, project_id=ctx.project_id,
    ) as uow:
        data = await goals.create(uow.session,ctx,body)
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/goals/{goal_id}/{action}")
async def manage_goal(
    request: Request, ctx: GoalManager, goal_id: UUID, action: Literal["check","cancel"]
) -> ApiResult[goals.InventoryGoal]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        user_id=ctx.user_id, tenant_id=ctx.tenant_id, project_id=ctx.project_id,
    ) as uow:
        data = await goals.advance(uow.session,goal_id,cancel=action=="cancel")
        assert data
    return ApiResult(data=data, request_id=request.state.request_id)


@router.post("/coordinate")
async def coordinate_business(
    request: Request,
    body: AgentRunRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
) -> ApiResult[BusinessPlan]:
    async with ScopedUnitOfWork(
        create_session_factory(request.app.state.db_engine),
        tenant_id=ctx.tenant_id, project_id=ctx.project_id, user_id=ctx.user_id,
    ) as uow:
        await uow.session.execute(text("SET TRANSACTION READ ONLY"))
        await uow.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        plan = await coordinate(uow.session, ctx.permissions, body.instruction.strip())
    return ApiResult(data=plan, request_id=request.state.request_id)


@router.post("/plan", response_model=ApiResult[VehiclePlan])
async def plan_vehicle(
    request: Request, body: AgentRunRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[VehiclePlan]:
    """Plan a single vehicle task, run reads and return an unsubmitted draft."""
    request_id = request.state.request_id
    result = await service.plan_vehicle(ctx, body.instruction, request_id)
    return ApiResult(data=result, request_id=request_id)


@router.post(
    "/run",
    response_model=ApiResult[AgentRunResponse],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        422: {"model": ApiError},
    },
)
async def run_agent(
    request: Request,
    body: AgentRunRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_QA_QUERY))],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[AgentRunResponse]:
    """Invoke controlled agent: read tools run immediately; write tools queue for approval."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    res = await service.run_agent(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=res, request_id=request_id)


@router.post(
    "/price-adjustments",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[PriceAdjustmentSubmission],
    responses={403: {"model": ApiError}, 404: {"model": ApiError},
               409: {"model": ApiError}, 428: {"model": ApiError}},
)
async def request_price_adjustment(
    request: Request,
    body: PriceAdjustmentRequest,
    ctx: Annotated[
        VerifiedContext, Depends(require_project_permission(PERM_PROJECT_AGENT_PRICE_ADJUST))
    ],
    service: Annotated[AgentService, Depends(get_agent_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)] = None,
) -> ApiResult[PriceAdjustmentSubmission]:
    assert ctx.tenant_id is not None and ctx.project_id is not None
    if not idempotency_key or not idempotency_key.strip():
        raise AppError(
            status_code=428, code="IDEMPOTENCY_KEY_REQUIRED", message="Idempotency-Key is required",
        )
    data = await service.request_price_adjustment(
        ctx=ctx, tenant_id=ctx.tenant_id, project_id=ctx.project_id, body=body,
        idempotency_key=idempotency_key.strip(), request_id=request.state.request_id,
    )
    return ApiResult(data=data, request_id=request.state.request_id)


@router.get(
    "/approvals",
    response_model=ApiResult[Page[ApprovalItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_approvals(
    request: Request,
    ctx: Annotated[
        VerifiedContext,
        Depends(
            require_any_project_permission(
                PERM_PROJECT_QA_QUERY, PERM_PROJECT_AGENT_WORK_ORDER_CREATE
            )
        ),
    ],
    service: Annotated[AgentService, Depends(get_agent_service)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> ApiResult[Page[ApprovalItem]]:
    """List project-scoped agent write-tool approval tasks."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await service.list_approvals(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        status_filter=status_filter,
    )
    return ApiResult(data=page, request_id=request_id)


@router.get("/approvals/{approval_id}", response_model=ApiResult[ApprovalItem])
async def get_approval(
    request: Request,
    approval_id: UUID,
    ctx: Annotated[
        VerifiedContext,
        Depends(
            require_any_project_permission(
                PERM_PROJECT_QA_QUERY, PERM_PROJECT_AGENT_WORK_ORDER_CREATE
            )
        ),
    ],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[ApprovalItem]:
    assert ctx.tenant_id is not None and ctx.project_id is not None
    page = await service.list_approvals(
        ctx=ctx, tenant_id=ctx.tenant_id, project_id=ctx.project_id, approval_id=approval_id,
    )
    if not page.items:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Approval not found")
    return ApiResult(data=page.items[0], request_id=request.state.request_id)


@router.post(
    "/approvals/{approval_id}/decision",
    response_model=ApiResult[ApprovalItem],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def decide_approval(
    request: Request,
    approval_id: UUID,
    body: ApprovalDecisionRequest,
    ctx: Annotated[
        VerifiedContext, Depends(require_project_permission(PERM_PROJECT_AGENT_APPROVAL_DECIDE))
    ],
    service: Annotated[AgentService, Depends(get_agent_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[ApprovalItem]:
    """Approve and execute a pending write tool call, or reject it (authorized approver)."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            code="IDEMPOTENCY_KEY_REQUIRED",
            message="Idempotency-Key header is required",
        )
    request_id = getattr(request.state, "request_id", "-")
    item = await service.decide_approval(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        approval_id=approval_id,
        body=body,
        idempotency_key=idempotency_key.strip(),
        request_id=request_id,
    )
    return ApiResult(data=item, request_id=request_id)


@router.get(
    "/work-orders",
    response_model=ApiResult[Page[WorkOrderItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_work_orders(
    request: Request,
    ctx: Annotated[
        VerifiedContext,
        Depends(
            require_any_project_permission(
                PERM_PROJECT_QA_QUERY, PERM_PROJECT_AGENT_WORK_ORDER_CREATE
            )
        ),
    ],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> ApiResult[Page[WorkOrderItem]]:
    """List approved after-sales work orders created within current project RLS scope."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await service.list_work_orders(
        ctx=ctx, tenant_id=ctx.tenant_id, project_id=ctx.project_id
    )
    return ApiResult(data=page, request_id=request_id)
