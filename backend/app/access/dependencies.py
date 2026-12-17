"""FastAPI dependencies for authentication, real-time revocation, and RBAC."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Header, Path, Request

from app.access.service import AccessService, VerifiedContext
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.errors import AppError
from app.core.security import decode_access_token


def get_access_service(request: Request) -> AccessService:
    """Resolve or initialize AccessService from app state."""
    service: AccessService | None = getattr(request.app.state, "access_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = AccessService(session_factory)
        request.app.state.access_service = service
    return service


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError(
            status_code=401,
            code="SESSION_EXPIRED",
            message="Missing Bearer authorization header",
        )
    token = authorization[7:].strip()
    if not token:
        raise AppError(
            status_code=401,
            code="SESSION_EXPIRED",
            message="Empty Bearer token",
        )
    return token


async def get_authenticated_context(
    request: Request,
    access_service: Annotated[AccessService, Depends(get_access_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> VerifiedContext:
    """Authenticate Bearer JWT and verify live session + user status in PostgreSQL."""
    settings: Settings = request.app.state.settings
    token = _extract_bearer_token(authorization)
    claims = decode_access_token(
        token,
        keys_by_kid=settings.all_jwt_keys(),
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    return await access_service.verify_realtime_context(
        user_id=claims.user_id,
        session_id=claims.session_id,
    )


async def require_platform_admin(
    ctx: Annotated[VerifiedContext, Depends(get_authenticated_context)],
) -> VerifiedContext:
    """Require explicit platform_admin role."""
    if not ctx.is_platform_admin:
        raise AppError(
            status_code=403,
            code="ACTION_FORBIDDEN",
            message="Platform administrator role required",
        )
    return ctx


async def get_tenant_context(
    request: Request,
    tenant_id: Annotated[UUID, Path(...)],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> VerifiedContext:
    """Verify live user + active tenant membership."""
    settings: Settings = request.app.state.settings
    token = _extract_bearer_token(authorization)
    claims = decode_access_token(
        token,
        keys_by_kid=settings.all_jwt_keys(),
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    return await access_service.verify_realtime_context(
        user_id=claims.user_id,
        session_id=claims.session_id,
        tenant_id=tenant_id,
    )


async def get_project_context(
    request: Request,
    tenant_id: Annotated[UUID, Path(...)],
    project_id: Annotated[UUID, Path(...)],
    access_service: Annotated[AccessService, Depends(get_access_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> VerifiedContext:
    """Verify live user + active tenant + active project membership."""
    settings: Settings = request.app.state.settings
    token = _extract_bearer_token(authorization)
    claims = decode_access_token(
        token,
        keys_by_kid=settings.all_jwt_keys(),
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    return await access_service.verify_realtime_context(
        user_id=claims.user_id,
        session_id=claims.session_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )


def require_tenant_permission(
    permission: str,
) -> Callable[..., Coroutine[Any, Any, VerifiedContext]]:
    """Dependency factory verifying a specific tenant-level permission."""

    async def _checker(
        ctx: Annotated[VerifiedContext, Depends(get_tenant_context)],
    ) -> VerifiedContext:
        if permission not in ctx.permissions:
            raise AppError(
                status_code=403,
                code="ACTION_FORBIDDEN",
                message=f"Missing required permission: {permission}",
            )
        return ctx

    return _checker


def require_project_permission(
    permission: str,
) -> Callable[..., Coroutine[Any, Any, VerifiedContext]]:
    """Dependency factory verifying a specific project-level permission."""

    async def _checker(
        ctx: Annotated[VerifiedContext, Depends(get_project_context)],
    ) -> VerifiedContext:
        if permission not in ctx.permissions:
            raise AppError(
                status_code=403,
                code="ACTION_FORBIDDEN",
                message=f"Missing required permission: {permission}",
            )
        return ctx

    return _checker


def require_any_project_permission(
    *permissions: str,
) -> Callable[..., Coroutine[Any, Any, VerifiedContext]]:
    """Dependency factory verifying at least one project-level permission."""

    async def _checker(
        ctx: Annotated[VerifiedContext, Depends(get_project_context)],
    ) -> VerifiedContext:
        if not any(permission in ctx.permissions for permission in permissions):
            raise AppError(
                status_code=403,
                code="ACTION_FORBIDDEN",
                message=f"Missing required permission: {' or '.join(permissions)}",
            )
        return ctx

    return _checker
