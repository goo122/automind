"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.middleware import RequestContextMiddleware
from app.api.v1.health import build_error_response
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.core.metrics import record_security_event
from app.core.schemas import ApiError, ErrorDetail
from app.core.storage import S3ObjectStorage
from app.model_gateway.adapters import register_adapters

logger = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)
    register_adapters()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved_settings.database_url)
        analytics_engine = create_engine(resolved_settings.analytics_database_url)
        storage = S3ObjectStorage(
            endpoint_url=resolved_settings.s3_endpoint_url,
            access_key=resolved_settings.s3_access_key,
            secret_key=resolved_settings.s3_secret_key,
            bucket=resolved_settings.s3_bucket,
            region=resolved_settings.s3_region,
        )
        app.state.db_engine = engine
        app.state.analytics_db_engine = analytics_engine
        app.state.s3_storage = storage
        logger.info("api_startup", app_env=resolved_settings.app_env)
        try:
            yield
        finally:
            await engine.dispose()
            await analytics_engine.dispose()
            logger.info("api_shutdown")

    app = FastAPI(
        title="AutoMind Enterprise Automotive Assistant API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        if exc.code == "OUTBOUND_POLICY_DENIED":
            record_security_event("outbound_blocked")
        elif exc.code == "PROJECT_FROZEN":
            record_security_event("project_frozen")
        request_id = getattr(request.state, "request_id", "-")
        body = ApiError(
            error=ErrorDetail(code=exc.code, message=exc.message, details=exc.details),
            request_id=request_id,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(),
            headers=exc.headers,
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "-")
        return build_error_response(
            status_code=exc.status_code,
            code="HTTP_ERROR",
            message=str(exc.detail),
            request_id=request_id,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        _ = exc
        request_id = getattr(request.state, "request_id", "-")
        return build_error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="INVALID_INPUT",
            message="Request validation failed",
            request_id=request_id,
        )

    return app
