"""Dual-branch audit event endpoints (tenant scope vs project scope)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.access.dependencies import require_project_permission, require_tenant_permission
from app.access.permissions import PERM_PROJECT_AUDIT_READ, PERM_TENANT_AUDIT_READ
from app.access.service import VerifiedContext
from app.audit.schemas import AuditEventItem
from app.audit.service import AuditQueryService
from app.core.db import create_session_factory
from app.core.schemas import ApiError, ApiResult, Page

router = APIRouter(prefix="/api/v1", tags=["audit"])


def _get_audit_service(request: Request) -> AuditQueryService:
    service: AuditQueryService | None = getattr(request.app.state, "audit_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = AuditQueryService(session_factory)
        request.app.state.audit_service = service
    return service


@router.get(
    "/tenants/{tenant_id}/audit-events",
    response_model=ApiResult[Page[AuditEventItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_tenant_audit_events(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_tenant_permission(PERM_TENANT_AUDIT_READ))],
    action: Annotated[str | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[Page[AuditEventItem]]:
    """List tenant-management audit events (project_id IS NULL)."""
    assert ctx.tenant_id is not None
    request_id = getattr(request.state, "request_id", "-")
    service = _get_audit_service(request)
    page = await service.list_tenant_events(
        actor_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        action_filter=action,
        since=since,
        until=until,
        cursor=cursor,
        page_size=page_size,
        request_id=request_id,
    )
    return ApiResult(data=page, request_id=request_id)


@router.get(
    "/tenants/{tenant_id}/projects/{project_id}/audit-events",
    response_model=ApiResult[Page[AuditEventItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_project_audit_events(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_AUDIT_READ))],
    action: Annotated[str | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[Page[AuditEventItem]]:
    """List project-scoped audit events (requires project_admin or auditor)."""
    assert ctx.tenant_id is not None and ctx.project_id is not None
    request_id = getattr(request.state, "request_id", "-")
    service = _get_audit_service(request)
    page = await service.list_project_events(
        actor_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        project_id=ctx.project_id,
        action_filter=action,
        since=since,
        until=until,
        cursor=cursor,
        page_size=page_size,
        request_id=request_id,
    )
    return ApiResult(data=page, request_id=request_id)
