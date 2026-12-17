"""Tenant and tenant-membership API endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.access.dependencies import (
    get_access_service,
    get_authenticated_context,
    require_tenant_permission,
)
from app.access.permissions import (
    PERM_TENANT_MEMBER_MANAGE_MEMBER,
    PERM_TENANT_MEMBER_READ,
)
from app.access.schemas import TenantMemberItem, UpsertTenantMemberRequest
from app.access.service import AccessService, VerifiedContext
from app.core.schemas import ApiError, ApiResult, Page
from app.identity.schemas import TenantSummary

router = APIRouter(prefix="/api/v1/tenants", tags=["tenants"])


@router.get(
    "",
    response_model=ApiResult[Page[TenantSummary]],
    responses={401: {"model": ApiError}},
)
async def list_tenants(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(get_authenticated_context)],
    access_service: Annotated[AccessService, Depends(get_access_service)],
) -> ApiResult[Page[TenantSummary]]:
    """List tenants where the authenticated user holds an active membership."""
    request_id = getattr(request.state, "request_id", "-")
    page = await access_service.list_my_tenants(user_id=ctx.user_id)
    return ApiResult(data=page, request_id=request_id)


@router.get(
    "/{tenant_id}/members",
    response_model=ApiResult[Page[TenantMemberItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_tenant_members(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_tenant_permission(PERM_TENANT_MEMBER_READ))],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[Page[TenantMemberItem]]:
    """List memberships inside an authorized tenant."""
    request_id = getattr(request.state, "request_id", "-")
    page = await access_service.list_tenant_members(
        ctx=ctx,
        cursor=cursor,
        page_size=page_size,
    )
    return ApiResult(data=page, request_id=request_id)


@router.put(
    "/{tenant_id}/members/{user_id}",
    response_model=ApiResult[TenantMemberItem],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        412: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def upsert_tenant_member(
    request: Request,
    user_id: UUID,
    body: UpsertTenantMemberRequest,
    ctx: Annotated[
        VerifiedContext,
        Depends(require_tenant_permission(PERM_TENANT_MEMBER_MANAGE_MEMBER)),
    ],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> ApiResult[TenantMemberItem]:
    """Add or update a tenant membership with optimistic locking."""
    request_id = getattr(request.state, "request_id", "-")
    item = await access_service.upsert_tenant_member(
        ctx=ctx,
        target_user_id=user_id,
        body=body,
        if_match=if_match,
        if_none_match=if_none_match,
        request_id=request_id,
    )
    return ApiResult(data=item, request_id=request_id)


@router.delete(
    "/{tenant_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        412: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def delete_tenant_member(
    request: Request,
    user_id: UUID,
    ctx: Annotated[
        VerifiedContext,
        Depends(require_tenant_permission(PERM_TENANT_MEMBER_MANAGE_MEMBER)),
    ],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    """Remove tenant membership and cascade revoke project memberships in this tenant."""
    request_id = getattr(request.state, "request_id", "-")
    await access_service.delete_tenant_member(
        ctx=ctx,
        target_user_id=user_id,
        if_match=if_match,
        request_id=request_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
