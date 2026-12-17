"""Platform-admin endpoints for user lifecycle and tenant initialization."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.access.dependencies import get_access_service, require_platform_admin
from app.access.schemas import PlatformCreateTenantRequest, TenantDetail
from app.access.service import AccessService, VerifiedContext, parse_if_match_revision
from app.core.db import create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult
from app.identity.schemas import PlatformCreateUserRequest, PlatformUpdateUserRequest, UserSummary
from app.identity.service import IdentityService

router = APIRouter(prefix="/api/v1/platform", tags=["platform"])


def _get_identity_service(request: Request) -> IdentityService:
    service: IdentityService | None = getattr(request.app.state, "identity_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = IdentityService(session_factory, request.app.state.settings)
        request.app.state.identity_service = service
    return service


@router.post(
    "/users",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[UserSummary],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 409: {"model": ApiError}},
)
async def platform_create_user(
    request: Request,
    body: PlatformCreateUserRequest,
    ctx: Annotated[VerifiedContext, Depends(require_platform_admin)],
) -> ApiResult[UserSummary]:
    """Create a global user account (platform_admin only)."""
    request_id = getattr(request.state, "request_id", "-")
    service = _get_identity_service(request)
    user = await service.platform_create_user(
        actor_id=ctx.user_id,
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=user, request_id=request_id)


@router.patch(
    "/users/{user_id}",
    response_model=ApiResult[UserSummary],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        412: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def platform_update_user(
    request: Request,
    user_id: UUID,
    body: PlatformUpdateUserRequest,
    ctx: Annotated[VerifiedContext, Depends(require_platform_admin)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ApiResult[UserSummary]:
    """Globally enable or disable a user account with ETag lock (platform_admin only)."""
    expected_revision = parse_if_match_revision(if_match)
    request_id = getattr(request.state, "request_id", "-")
    service = _get_identity_service(request)
    user = await service.platform_update_user_status(
        actor_id=ctx.user_id,
        target_user_id=user_id,
        expected_revision=expected_revision,
        body=body,
        request_id=request_id,
    )
    return ApiResult(data=user, request_id=request_id)


@router.post(
    "/tenants",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[TenantDetail],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
    },
)
async def platform_create_tenant(
    request: Request,
    response: Response,
    body: PlatformCreateTenantRequest,
    ctx: Annotated[VerifiedContext, Depends(require_platform_admin)],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[TenantDetail]:
    """Create a tenant with its initial tenant_owner (idempotent, platform_admin only)."""
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="Idempotency-Key header is required",
        )
    request_id = getattr(request.state, "request_id", "-")
    tenant, replayed = await access_service.platform_create_tenant(
        actor_id=ctx.user_id,
        idempotency_key=idempotency_key.strip(),
        body=body,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=tenant, request_id=request_id)
