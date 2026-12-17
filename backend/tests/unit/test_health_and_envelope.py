"""Tests for liveness/readiness probes, ApiResult/ApiError envelopes, and security headers."""

from __future__ import annotations

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_health_live_and_request_id() -> None:
    app = create_app(Settings())
    client = TestClient(app)

    resp = client.get("/health/live", headers={"X-Request-ID": "req-m0-live"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["X-Request-ID"] == "req-m0-live"
    assert "Cache-Control" not in resp.headers


def test_health_ready_ok_and_503() -> None:
    app = create_app(Settings())

    async def _db_ok() -> tuple[bool, str]:
        return True, "revision=0001_m0_init_extensions"

    async def _s3_ok() -> tuple[bool, str]:
        return True, "bucket=automind-dev-private,versioning=Enabled"

    app.state.db_ready_check = _db_ok
    app.state.s3_ready_check = _s3_ok
    client = TestClient(app)

    ok_resp = client.get("/health/ready")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "ready"

    async def _s3_fail() -> tuple[bool, str]:
        return False, "bucket versioning status=Disabled"

    app.state.s3_ready_check = _s3_fail
    fail_resp = client.get("/health/ready")
    assert fail_resp.status_code == 503
    assert fail_resp.json()["status"] == "unavailable"


def test_meta_probe_envelope_and_no_store() -> None:
    app = create_app(Settings())
    client = TestClient(app)

    resp = client.get("/api/v1/meta/probe")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Request-ID"]
    body = resp.json()
    assert body["request_id"] == resp.headers["X-Request-ID"]
    assert body["data"]["service"] == "automind-api"
    assert body["data"]["model_provider"] == "fake"


def test_http_exception_uses_api_error_envelope() -> None:
    app = create_app(Settings())

    @app.get("/api/v1/test-error")
    async def _raise_error() -> None:
        raise HTTPException(status_code=404, detail="Not found")

    client = TestClient(app)
    resp = client.get("/api/v1/test-error", headers={"X-Request-ID": "req-err-1"})
    assert resp.status_code == 404
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.json() == {
        "error": {"code": "HTTP_ERROR", "message": "Not found", "details": None},
        "request_id": "req-err-1",
    }
