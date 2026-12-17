"""Authentication endpoints: login, refresh rotation, logout, me, and password change."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.access.dependencies import get_authenticated_context
from app.access.service import VerifiedContext
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.errors import AppError
from app.core.schemas import ApiError, ApiResult
from app.identity.oidc import (
    OIDC_STATE_COOKIE_NAME,
    build_oidc_authorize_url,
    decode_oidc_state,
    exchange_oidc_code,
    verify_oidc_id_token,
)
from app.identity.schemas import (
    AuthTokenData,
    ChangePasswordRequest,
    LoginRequest,
    MeData,
    OidcAuthorizeData,
    OidcCallbackRequest,
    OidcConfigData,
)
from app.identity.service import IdentityService

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _get_identity_service(request: Request) -> IdentityService:
    service: IdentityService | None = getattr(request.app.state, "identity_service", None)
    if service is None:
        session_factory = create_session_factory(request.app.state.db_engine)
        service = IdentityService(session_factory, request.app.state.settings)
        request.app.state.identity_service = service
    return service


def _validate_origin(request: Request, settings: Settings) -> None:
    origin = request.headers.get("Origin")
    if origin is not None and origin not in settings.allowed_origins:
        raise AppError(
            status_code=403,
            code="ACTION_FORBIDDEN",
            message="Origin is not allowed for cookie session operation",
        )


def _set_refresh_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_token,
        max_age=settings.refresh_token_ttl_seconds,
        httponly=True,
        secure=settings.app_env != "development",
        samesite="lax",
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        httponly=True,
        secure=settings.app_env != "development",
        samesite="lax",
        path="/api/v1/auth",
    )


@router.post(
    "/login",
    response_model=ApiResult[AuthTokenData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}},
)
async def login(
    request: Request,
    response: Response,
    body: LoginRequest,
) -> ApiResult[AuthTokenData]:
    """Authenticate email + password and issue access JWT + HttpOnly refresh cookie."""
    settings: Settings = request.app.state.settings
    request_id = getattr(request.state, "request_id", "-")
    service = _get_identity_service(request)
    token_data, raw_refresh = await service.login(
        email=body.email,
        password=body.password,
        request_id=request_id,
    )
    _set_refresh_cookie(response, settings, raw_refresh)
    return ApiResult(data=token_data, request_id=request_id)


@router.post(
    "/refresh",
    response_model=ApiResult[AuthTokenData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}},
)
async def refresh_token(
    request: Request,
    response: Response,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> ApiResult[AuthTokenData]:
    """Rotate refresh cookie and detect reuse attacks."""
    settings: Settings = request.app.state.settings
    _validate_origin(request, settings)
    request_id = getattr(request.state, "request_id", "-")
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    service = _get_identity_service(request)
    try:
        token_data, new_refresh = await service.refresh(
            raw_refresh_token=raw_cookie,
            csrf_header=x_csrf_token,
            request_id=request_id,
        )
    except AppError:
        _clear_refresh_cookie(response, settings)
        raise
    _set_refresh_cookie(response, settings, new_refresh)
    return ApiResult(data=token_data, request_id=request_id)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={403: {"model": ApiError}},
)
async def logout(
    request: Request,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Response:
    """Revoke current refresh session family and clear cookie."""
    settings: Settings = request.app.state.settings
    _validate_origin(request, settings)
    request_id = getattr(request.state, "request_id", "-")
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    service = _get_identity_service(request)
    await service.logout(
        raw_refresh_token=raw_cookie,
        csrf_header=x_csrf_token,
        request_id=request_id,
    )
    resp = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_refresh_cookie(resp, settings)
    return resp


@router.get(
    "/me",
    response_model=ApiResult[MeData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}},
)
async def get_me(
    request: Request,
    ctx: Annotated[VerifiedContext, Depends(get_authenticated_context)],
) -> ApiResult[MeData]:
    """Return authenticated user details and authorized active tenants."""
    request_id = getattr(request.state, "request_id", "-")
    service = _get_identity_service(request)
    data = await service.get_me(
        user_id=ctx.user_id,
        is_platform_admin=ctx.is_platform_admin,
    )
    return ApiResult(data=data, request_id=request_id)


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"model": ApiError}, 403: {"model": ApiError}},
)
async def change_password(
    request: Request,
    body: ChangePasswordRequest,
    ctx: Annotated[VerifiedContext, Depends(get_authenticated_context)],
) -> Response:
    """Change current user's local password and revoke other session families."""
    request_id = getattr(request.state, "request_id", "-")
    service = _get_identity_service(request)
    await service.change_password(
        user_id=ctx.user_id,
        current_session_id=ctx.session_id,
        payload=(body.old_password, body.new_password),
        request_id=request_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/oidc/config",
    response_model=ApiResult[OidcConfigData],
)
async def get_oidc_config(request: Request) -> ApiResult[OidcConfigData]:
    """Return whether enterprise OIDC SSO is enabled for the login screen."""
    settings: Settings = request.app.state.settings
    request_id = getattr(request.state, "request_id", "-")
    return ApiResult(
        data=OidcConfigData(
            enabled=settings.oidc_enabled,
            provider_name=settings.oidc_provider_name,
            display_name=settings.oidc_display_name,
        ),
        request_id=request_id,
    )


@router.get(
    "/oidc/authorize",
    response_model=ApiResult[OidcAuthorizeData],
    responses={404: {"model": ApiError}, 503: {"model": ApiError}},
)
async def oidc_authorize(request: Request, response: Response) -> ApiResult[OidcAuthorizeData]:
    """Start PKCE OIDC authorization and set transient signed state cookie."""
    settings: Settings = request.app.state.settings
    request_id = getattr(request.state, "request_id", "-")
    origin = request.headers.get("Origin")
    if not origin and request.url.scheme and request.url.netloc:
        origin = f"{request.url.scheme}://{request.url.netloc}"
    auth_url, state, state_cookie = build_oidc_authorize_url(settings, request_origin=origin)
    response.set_cookie(
        key=OIDC_STATE_COOKIE_NAME,
        value=state_cookie,
        max_age=300,
        httponly=True,
        secure=settings.app_env != "development",
        samesite="lax",
        path="/api/v1/auth",
    )
    return ApiResult(
        data=OidcAuthorizeData(authorization_url=auth_url, state=state),
        request_id=request_id,
    )


@router.post(
    "/oidc/callback",
    response_model=ApiResult[AuthTokenData],
    responses={401: {"model": ApiError}, 403: {"model": ApiError}, 502: {"model": ApiError}},
)
async def oidc_callback(
    request: Request,
    response: Response,
    body: OidcCallbackRequest,
) -> ApiResult[AuthTokenData]:
    """Verify OIDC callback state + ID token and establish local AutoMind session."""
    settings: Settings = request.app.state.settings
    _validate_origin(request, settings)
    request_id = getattr(request.state, "request_id", "-")
    state_data = decode_oidc_state(settings, request.cookies.get(OIDC_STATE_COOKIE_NAME))
    response.delete_cookie(
        key=OIDC_STATE_COOKIE_NAME,
        httponly=True,
        secure=settings.app_env != "development",
        samesite="lax",
        path="/api/v1/auth",
    )
    if state_data["state"] != body.state:
        raise AppError(
            status_code=401,
            code="INVALID_OIDC_STATE",
            message="OIDC state mismatch",
        )

    raw_id_token = (body.id_token or "").strip()
    if not raw_id_token:
        if not body.code or not body.code.strip():
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message="Either authorization code or id_token is required",
            )
        raw_id_token = await exchange_oidc_code(
            settings,
            code=body.code.strip(),
            code_verifier=state_data["code_verifier"],
            redirect_uri=state_data["redirect_uri"],
        )

    claims = await verify_oidc_id_token(
        settings,
        id_token=raw_id_token,
        expected_nonce=state_data["nonce"],
    )
    service = _get_identity_service(request)
    token_data, raw_refresh = await service.login_with_oidc(
        issuer=claims.issuer,
        subject=claims.subject,
        request_id=request_id,
    )
    _set_refresh_cookie(response, settings, raw_refresh)
    return ApiResult(data=token_data, request_id=request_id)
