"""Health probes and M0 metadata probe endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import check_database_ready
from app.core.metrics import metrics_registry, update_operational_gauges
from app.core.schemas import ApiError, ApiResult, ErrorDetail

router = APIRouter()


class LiveStatus(BaseModel):
    """Liveness response payload."""

    status: str


class DependencyCheck(BaseModel):
    """Individual dependency readiness status."""

    ok: bool
    detail: str


class ReadyStatus(BaseModel):
    """Readiness probe status payload."""

    status: str
    database: DependencyCheck
    storage: DependencyCheck


class ProbeData(BaseModel):
    """M0 baseline probe payload for frontend OpenAPI verification."""

    service: str
    version: str
    app_env: str
    model_provider: str
    malware_scanner: str


@router.get("/health/live", response_model=LiveStatus, tags=["ops"])
async def health_live() -> LiveStatus:
    """Return process liveness."""
    return LiveStatus(status="ok")


@router.get(
    "/health/ready",
    response_model=ReadyStatus,
    responses={503: {"model": ReadyStatus}},
    tags=["ops"],
)
async def health_ready(request: Request) -> ReadyStatus | JSONResponse:
    """Verify PostgreSQL migration state and S3 versioning readiness."""
    db_checker = getattr(request.app.state, "db_ready_check", None)
    s3_checker = getattr(request.app.state, "s3_ready_check", None)

    if db_checker is not None:
        db_ok, db_detail = await db_checker()
    else:
        db_ok, db_detail = await check_database_ready(request.app.state.db_engine)

    if s3_checker is not None:
        s3_ok, s3_detail = await s3_checker()
    else:
        s3_ok, s3_detail = await request.app.state.s3_storage.check_ready()

    payload = ReadyStatus(
        status="ready" if (db_ok and s3_ok) else "unavailable",
        database=DependencyCheck(ok=db_ok, detail=db_detail),
        storage=DependencyCheck(ok=s3_ok, detail=s3_detail),
    )
    if not (db_ok and s3_ok):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
    return payload


@router.get(
    "/api/v1/meta/probe",
    response_model=ApiResult[ProbeData],
    responses={500: {"model": ApiError}, 503: {"model": ApiError}},
    tags=["meta"],
)
async def meta_probe(request: Request) -> ApiResult[ProbeData]:
    """Return non-sensitive runtime baseline metadata wrapped in ApiResult."""
    settings: Settings = request.app.state.settings
    request_id = getattr(request.state, "request_id", "-")
    return ApiResult(
        data=ProbeData(
            service="automind-api",
            version="0.1.0",
            app_env=settings.app_env,
            model_provider=settings.model_provider,
            malware_scanner=settings.malware_scanner,
        ),
        request_id=request_id,
    )


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> PlainTextResponse:
    """Expose low-cardinality Prometheus metrics for monitoring and alerting."""
    engine = getattr(request.app.state, "db_engine", None)
    if engine is not None:
        try:
            async with engine.connect() as conn:
                snap = (
                    await conn.execute(text("SELECT * FROM public.app_metrics_snapshot()"))
                ).mappings().first()
                if snap is not None:
                    total_calls = int(snap["total_model_calls"] or 0)
                    unknown_calls = int(snap["unknown_model_calls"] or 0)
                    unknown_ratio = (unknown_calls / total_calls) if total_calls > 0 else 0.0
                    update_operational_gauges(
                        oldest_queued_seconds=float(snap["oldest_queued_seconds"] or 0.0),
                        queued_jobs=int(snap["queued_jobs"] or 0),
                        running_jobs=int(snap["running_jobs"] or 0),
                        failed_jobs=int(snap["failed_jobs"] or 0),
                        unknown_calls_ratio=unknown_ratio,
                    )
        except Exception:  # noqa: BLE001
            # Keep /metrics resilient during Expand window or partial outages
            pass
    return PlainTextResponse(
        content=metrics_registry.render_prometheus_text(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


def build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
) -> JSONResponse:
    """Create canonical ApiError JSON response."""
    body = ApiError(
        error=ErrorDetail(code=code, message=message),
        request_id=request_id,
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())
