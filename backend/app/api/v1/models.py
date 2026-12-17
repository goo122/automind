"""Model governance, project AI settings, platform probes, and tenant usage routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request

from app.access.dependencies import (
    require_platform_admin,
    require_project_permission,
    require_tenant_permission,
)
from app.access.permissions import (
    PERM_PROJECT_KB_MANAGE,
    PERM_PROJECT_KB_READ,
    PERM_TENANT_AUDIT_READ,
)
from app.access.service import VerifiedContext
from app.core.db import create_session_factory
from app.core.schemas import ApiError, ApiResult
from app.model_gateway.gateway import ModelGatewayService
from app.model_gateway.schemas import (
    ModelProbeResult,
    ModelProfileSummary,
    ProjectAiSettingsDetail,
    TenantUsageSummary,
    UpdateProjectAiSettingsRequest,
)

router = APIRouter(tags=["models"])


def get_model_gateway_service(request: Request) -> ModelGatewayService:
    """Resolve or initialize ModelGatewayService from app state."""
    service: ModelGatewayService | None = getattr(request.app.state, "model_gateway_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = ModelGatewayService(
            session_factory=session_factory,
            settings=request.app.state.settings,
        )
        request.app.state.model_gateway_service = service
    return service


@router.get(
    "/api/v1/tenants/{tenant_id}/projects/{project_id}/model-profiles",
    response_model=ApiResult[list[ModelProfileSummary]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_project_model_profiles(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    gateway: Annotated[ModelGatewayService, Depends(get_model_gateway_service)],
) -> ApiResult[list[ModelProfileSummary]]:
    """List tenant-approved model profiles selectable by this project."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    profiles = await gateway.list_project_model_profiles(
        ctx=ctx, tenant_id=ctx.tenant_id, project_id=ctx.project_id
    )
    return ApiResult(data=profiles, request_id=request_id)


@router.get(
    "/api/v1/tenants/{tenant_id}/projects/{project_id}/ai-settings",
    response_model=ApiResult[ProjectAiSettingsDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_project_ai_settings(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_READ))],
    gateway: Annotated[ModelGatewayService, Depends(get_model_gateway_service)],
) -> ApiResult[ProjectAiSettingsDetail]:
    """Get project AI model and budget settings."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    detail = await gateway.get_project_ai_settings(
        ctx=ctx, tenant_id=ctx.tenant_id, project_id=ctx.project_id
    )
    return ApiResult(data=detail, request_id=request_id)


@router.put(
    "/api/v1/tenants/{tenant_id}/projects/{project_id}/ai-settings",
    response_model=ApiResult[ProjectAiSettingsDetail],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def update_project_ai_settings(
    request: Request,
    body: UpdateProjectAiSettingsRequest,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_KB_MANAGE))],
    gateway: Annotated[ModelGatewayService, Depends(get_model_gateway_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ApiResult[ProjectAiSettingsDetail]:
    """Update project AI settings using optimistic locking (If-Match)."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    detail = await gateway.update_project_ai_settings(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        if_match=if_match,
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=detail, request_id=request_id)


@router.post(
    "/api/v1/platform/model-profiles/{profile_id}/test",
    response_model=ApiResult[ModelProbeResult],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def test_model_profile(
    request: Request,
    profile_id: UUID,
    ctx: Annotated[VerifiedContext, Depends(require_platform_admin)],
    gateway: Annotated[ModelGatewayService, Depends(get_model_gateway_service)],
) -> ApiResult[ModelProbeResult]:
    """Platform-admin synthetic probe against a configured model profile."""
    request_id = getattr(request.state, "request_id", "-")
    result = await gateway.test_model_profile(ctx=ctx, profile_id=profile_id)
    return ApiResult(data=result, request_id=request_id)


@router.get(
    "/api/v1/tenants/{tenant_id}/usage-summary",
    response_model=ApiResult[TenantUsageSummary],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_tenant_usage_summary(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_tenant_permission(PERM_TENANT_AUDIT_READ))],
    gateway: Annotated[ModelGatewayService, Depends(get_model_gateway_service)],
    budget_date: Annotated[date | None, Query()] = None,
) -> ApiResult[TenantUsageSummary]:
    """Get tenant-level daily aggregated token/cost usage summary."""
    assert ctx.tenant_id is not None
    request_id = getattr(request.state, "request_id", "-")
    summary = await gateway.get_tenant_usage_summary(
        ctx=ctx, tenant_id=ctx.tenant_id, budget_date=budget_date
    )
    return ApiResult(data=summary, request_id=request_id)
