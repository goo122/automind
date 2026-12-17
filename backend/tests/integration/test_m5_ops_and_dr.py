"""M5 tests: low-cardinality Prometheus /metrics, security ledger, and DR freeze controls."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_A2_ID,
    PROJECT_B1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m1_fixtures,
)
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.metrics import metrics_registry
from app.core.storage import S3ObjectStorage
from app.dr.service import Stage1DRService
from app.main import create_app


@pytest.fixture
async def m5_client() -> AsyncIterator[httpx.AsyncClient]:
    """Provide AsyncClient connected to live PostgreSQL/S3."""
    settings = get_settings()
    await _seed_m1_fixtures()
    app = create_app(settings)
    engine = create_engine(settings.database_url)
    app.state.db_engine = engine
    app.state.s3_storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
    finally:
        await engine.dispose()


async def test_metrics_low_cardinality_and_no_pii(m5_client: httpx.AsyncClient) -> None:
    """Prometheus /metrics exposes low-cardinality route templates and zero tenant UUIDs."""
    with pytest.raises(ValueError, match="forbidden"):
        metrics_registry.inc_counter("automind_test_bad", (("tenant_id", str(TENANT_A_ID)),))

    login_resp = await m5_client.post(
        "/api/v1/auth/login",
        json={"email": DEMO_USERS[4][1], "password": DEMO_PASSWORD},
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["data"]["access_token"]

    ok_resp = await m5_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ok_resp.status_code == 200

    # Cross-tenant denied call triggers 404/401/403 observability cleanly
    denied_resp = await m5_client.get(
        f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied_resp.status_code == 404

    metrics_resp = await m5_client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert "text/plain" in metrics_resp.headers["content-type"]
    body = metrics_resp.text
    assert "automind_http_requests_total{" in body
    assert "automind_http_request_duration_seconds_bucket{" in body
    assert "automind_ingestion_oldest_queued_seconds" in body
    assert "automind_budget_unknown_calls_ratio" in body
    assert 'route_template="/api/v1/tenants/{tenant_id}/projects/{project_id}"' in body
    # Strictly no high-cardinality tenant/project UUIDs in exported labels
    assert str(TENANT_A_ID) not in body
    assert str(PROJECT_A1_ID) not in body
    assert "tenant_id=" not in body


async def test_project_freeze_blocks_access_and_unfreeze_restores(
    m5_client: httpx.AsyncClient,
    tmp_path: Path,
) -> None:
    """Frozen project rejects requests with 503 PROJECT_FROZEN until reconciled & unfrozen."""
    settings = get_settings()
    dr_svc = Stage1DRService(database_url=settings.migrator_database_url)
    padmin_login = await m5_client.post(
        "/api/v1/auth/login",
        json={"email": DEMO_USERS[3][1], "password": DEMO_PASSWORD},
    )
    assert padmin_login.status_code == 200
    token = padmin_login.json()["data"]["access_token"]

    # Record a sample ledger event and verify export + freeze on tail gap
    mig_engine = create_engine(settings.migrator_database_url)
    try:
        async with mig_engine.begin() as conn:
            await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
            seq_no = int(
                (
                    await conn.execute(
                        text(
                            "SELECT public.app_record_security_ledger("
                            ":tid, :pid, 'doc_withdrawn', :target, :actor, CAST(:meta AS jsonb)"
                            ")"
                        ),
                        {
                            "tid": TENANT_A_ID,
                            "pid": PROJECT_A2_ID,
                            "target": PROJECT_A2_ID,
                            "actor": DEMO_USERS[3][0],
                            "meta": '{"test": "m5_freeze"}',
                        },
                    )
                ).scalar_one()
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO public.project_freeze_states (
                        tenant_id, project_id, frozen, freeze_reason,
                        expected_seq_no, replayed_seq_no, frozen_at, updated_at
                    ) VALUES (
                        :tid, :pid, true, 'DR_LEDGER_TAIL_GAP', :exp, :rep, now(), now()
                    )
                    ON CONFLICT (tenant_id, project_id) DO UPDATE
                    SET frozen = true,
                        freeze_reason = 'DR_LEDGER_TAIL_GAP',
                        expected_seq_no = :exp,
                        replayed_seq_no = :rep,
                        updated_at = now()
                    """
                ),
                {
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A2_ID,
                    "exp": seq_no + 1,
                    "rep": seq_no,
                },
            )
        await mig_engine.dispose()

        # Project A2 is frozen (503), while unaffected Project A1 stays open (200)
        frozen_resp = await m5_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A2_ID}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert frozen_resp.status_code == 503
        assert frozen_resp.json()["error"]["code"] == "PROJECT_FROZEN"

        open_resp = await m5_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert open_resp.status_code == 200

        # Export ledger manifest test
        ledger_file = tmp_path / "ledger.jsonl"
        manifest = await dr_svc.export_ledger(out_path=ledger_file, custodian="qa-custodian")
        assert manifest["last_acked_seq"] >= seq_no
        assert ledger_file.exists()

    finally:
        await dr_svc.unfreeze_project(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A2_ID,
            operator="test-operator",
            note="Restored after automated M5 freeze test",
        )

    restored_resp = await m5_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A2_ID}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert restored_resp.status_code == 200
