"""Request ID propagation, Prometheus metrics instrumentation, and no-store headers."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import request_id_ctx
from app.core.metrics import record_http_observation, record_security_event


def _resolve_route_template(request: Request) -> str:
    route = request.scope.get("route")
    path_attr = getattr(route, "path", None)
    if isinstance(path_attr, str) and path_attr:
        return path_attr
    if request.url.path in {"/health/live", "/health/ready", "/metrics"}:
        return request.url.path
    return "unmatched"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach X-Request-ID, record low-cardinality metrics, and emit no-store headers."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID")
        stripped = incoming_id.strip() if incoming_id else ""
        request_id = stripped if stripped else str(uuid.uuid4())
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        started = time.monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            duration = max(0.0, time.monotonic() - started)
            route_template = _resolve_route_template(request)
            if route_template != "/metrics":
                record_http_observation(
                    route_template=route_template,
                    method=request.method,
                    status_code=status_code,
                    duration_seconds=duration,
                )
            if status_code == 401:
                record_security_event("auth_denied")
            elif status_code == 403:
                record_security_event("cross_scope_denied")
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = request_id
        if request.url.path.startswith("/api/v1"):
            response.headers["Cache-Control"] = "no-store"
        return response
