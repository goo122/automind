"""Project metadata and project-membership API endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.access.dependencies import (
    get_access_service,
    get_tenant_context,
    require_project_permission,
    require_tenant_permission,
)
from app.access.permissions import (
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_MEMBER_READ,
    PERM_PROJECT_META_READ,
    PERM_TENANT_PROJECT_CREATE,
)
from app.access.schemas import (
    CreateProjectRequest,
    ProjectDetail,
    ProjectMemberItem,
    UpsertProjectMemberRequest,
)
from app.access.service import AccessService, VerifiedContext
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult, Page

router = APIRouter(prefix="/api/v1/tenants/{tenant_id}/projects", tags=["projects"])


@router.get(
    "",
    response_model=ApiResult[Page[ProjectDetail]],
    responses={401: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_projects(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(get_tenant_context)],
    access_service: Annotated[AccessService, Depends(get_access_service)],
) -> ApiResult[Page[ProjectDetail]]:
    """List authorized projects within the specified tenant."""
    assert ctx.tenant_id is not None
    request_id = getattr(request.state, "request_id", "-")
    page = await access_service.list_projects(user_id=ctx.user_id, tenant_id=ctx.tenant_id)
    return ApiResult(data=page, request_id=request_id)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResult[ProjectDetail],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        409: {"model": ApiError},
        422: {"model": ApiError},
    },
)
async def create_project(
    request: Request,
    response: Response,
    body: CreateProjectRequest,
    ctx: Annotated[VerifiedContext, Depends(require_tenant_permission(PERM_TENANT_PROJECT_CREATE))],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiResult[ProjectDetail]:
    """Create a project and assign its initial project_admin atomically."""
    assert ctx.tenant_id is not None
    if idempotency_key is None or not idempotency_key.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="Idempotency-Key header is required",
        )
    request_id = getattr(request.state, "request_id", "-")
    project, replayed = await access_service.create_project(
        ctx=ctx,
        tenant_id=ctx.tenant_id,
        idempotency_key=idempotency_key.strip(),
        body=body,
        request_id=request_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return ApiResult(data=project, request_id=request_id)


@router.get(
    "/{project_id}",
    response_model=ApiResult[ProjectDetail],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def get_project(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_META_READ))],
    access_service: Annotated[AccessService, Depends(get_access_service)],
) -> ApiResult[ProjectDetail]:
    """Return authorized project metadata."""
    request_id = getattr(request.state, "request_id", "-")
    project = await access_service.get_project(ctx=ctx)
    return ApiResult(data=project, request_id=request_id)


@router.get(
    "/{project_id}/members",
    response_model=ApiResult[Page[ProjectMemberItem]],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError}},
)
async def list_project_members(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(require_project_permission(PERM_PROJECT_MEMBER_READ))],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    cursor: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResult[Page[ProjectMemberItem]]:
    """List memberships inside an authorized project."""
    request_id = getattr(request.state, "request_id", "-")
    page = await access_service.list_project_members(
        ctx=ctx,
        cursor=cursor,
        page_size=page_size,
    )
    return ApiResult(data=page, request_id=request_id)


@router.put(
    "/{project_id}/members/{user_id}",
    response_model=ApiResult[ProjectMemberItem],
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        412: {"model": ApiError},
        422: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def upsert_project_member(
    request: Request,
    user_id: UUID,
    body: UpsertProjectMemberRequest,
    ctx: Annotated[
        VerifiedContext,
        Depends(require_project_permission(PERM_PROJECT_MEMBER_MANAGE_REGULAR)),
    ],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> ApiResult[ProjectMemberItem]:
    """Assign or update a project membership with ETag optimistic lock."""
    request_id = getattr(request.state, "request_id", "-")
    item = await access_service.upsert_project_member(
        ctx=ctx,
        target_user_id=user_id,
        body=body,
        if_match=if_match,
        if_none_match=if_none_match,
        request_id=request_id,
    )
    return ApiResult(data=item, request_id=request_id)


@router.delete(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        412: {"model": ApiError},
        428: {"model": ApiError},
    },
)
async def delete_project_member(
    request: Request,
    user_id: UUID,
    ctx: Annotated[
        VerifiedContext,
        Depends(require_project_permission(PERM_PROJECT_MEMBER_MANAGE_REGULAR)),
    ],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    """Revoke a project membership (takes effect on the next request)."""
    request_id = getattr(request.state, "request_id", "-")
    await access_service.delete_project_member(
        ctx=ctx,
        target_user_id=user_id,
        if_match=if_match,
        request_id=request_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
