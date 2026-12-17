"""M1 end-to-end API tests: login, scope discovery, immediate revocation, locks, and boundaries."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_B1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m1_fixtures,
)
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.storage import S3ObjectStorage
from app.main import create_app

PLATFORM_ADMIN_EMAIL = DEMO_USERS[0][1]
OWNER_A_EMAIL = DEMO_USERS[1][1]
TADMIN_A_EMAIL = DEMO_USERS[2][1]
PADMIN_A1_EMAIL = DEMO_USERS[3][1]
ANALYST_1_EMAIL = DEMO_USERS[4][1]
ANALYST_1_ID = DEMO_USERS[4][0]
OWNER_A_ID = DEMO_USERS[1][0]
CROSS_USER_EMAIL = DEMO_USERS[11][1]
CROSS_USER_ID = DEMO_USERS[11][0]


@pytest.fixture
async def api_client() -> AsyncIterator[httpx.AsyncClient]:
    """Provide AsyncClient wired to real PostgreSQL using automind_api role."""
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


async def _login(
    client: httpx.AsyncClient, email: str, password: str = DEMO_PASSWORD
) -> tuple[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    return str(data["access_token"]), str(data["csrf_token"])


async def test_m1_core_loop_login_select_access_revoke_immediate_loss(
    api_client: httpx.AsyncClient,
) -> None:
    """M1 milestone loop: login -> select tenant/project -> access -> revoke -> immediate loss."""
    analyst_token, _ = await _login(api_client, ANALYST_1_EMAIL)
    owner_token, _ = await _login(api_client, OWNER_A_EMAIL)

    # 1. Discover authorized tenants & projects
    tenants_resp = await api_client.get(
        "/api/v1/tenants", headers={"Authorization": f"Bearer {analyst_token}"}
    )
    assert tenants_resp.status_code == 200
    assert [UUID(t["id"]) for t in tenants_resp.json()["data"]["items"]] == [TENANT_A_ID]

    proj_resp = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert proj_resp.status_code == 200
    assert proj_resp.json()["data"]["project_role"] == "analyst"

    # Cross-tenant project probe returns 404 (not 403)
    cross_resp = await api_client.get(
        f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert cross_resp.status_code == 404
    assert cross_resp.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

    # 2. Fetch analyst's project membership revision and revoke it
    members_resp = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert members_resp.status_code == 200
    analyst_member = next(
        m for m in members_resp.json()["data"]["items"] if UUID(m["user_id"]) == ANALYST_1_ID
    )
    rev = analyst_member["revision"]

    # Missing If-Match -> 428; wrong If-Match -> 412
    no_hdr = await api_client.delete(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members/{ANALYST_1_ID}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert no_hdr.status_code == 428
    wrong_hdr = await api_client.delete(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members/{ANALYST_1_ID}",
        headers={"Authorization": f"Bearer {owner_token}", "If-Match": '"999"'},
    )
    assert wrong_hdr.status_code == 412

    del_resp = await api_client.delete(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members/{ANALYST_1_ID}",
        headers={"Authorization": f"Bearer {owner_token}", "If-Match": f'"{rev}"'},
    )
    assert del_resp.status_code == 204

    # 3. Using the SAME un-expired access token, next request immediately loses access!
    after_revoke = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert after_revoke.status_code == 404

    # Restore membership so demo seed remains intact for subsequent tests
    restore = await api_client.put(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members/{ANALYST_1_ID}",
        headers={"Authorization": f"Bearer {owner_token}", "If-None-Match": "*"},
        json={"role": "analyst", "status": "active"},
    )
    assert restore.status_code == 200


async def test_refresh_rotation_reuse_detection_and_csrf(api_client: httpx.AsyncClient) -> None:
    """Verify refresh token rotation, CSRF check, and family revocation upon token reuse."""
    access1, csrf1 = await _login(api_client, ANALYST_1_EMAIL)
    old_cookie = api_client.cookies.get("automind_refresh_token")
    assert old_cookie

    # Missing CSRF -> 403
    bad_csrf = await api_client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": "wrong"})
    assert bad_csrf.status_code == 403

    # Re-attach valid cookie because failed refresh clears cookie
    api_client.cookies.set("automind_refresh_token", old_cookie, path="/api/v1/auth")
    ref_ok = await api_client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf1, "Origin": "http://testserver"},
    )
    assert ref_ok.status_code == 200
    new_access = ref_ok.json()["data"]["access_token"]
    new_csrf = ref_ok.json()["data"]["csrf_token"]
    assert new_access != access1

    # Replay the ALREADY-ROTATED old refresh cookie -> triggers family revocation!
    api_client.cookies.set("automind_refresh_token", old_cookie, path="/api/v1/auth")
    reuse_resp = await api_client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf1},
    )
    assert reuse_resp.status_code == 401
    assert reuse_resp.json()["error"]["code"] == "SESSION_EXPIRED"

    # Both the old and newly issued access tokens in the same family are now invalid
    check_new = await api_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}
    )
    assert check_new.status_code == 401
    _ = new_csrf


async def test_cross_tenant_revocation_isolation_and_platform_disable(
    api_client: httpx.AsyncClient,
) -> None:
    """Removing cross_user from Tenant A must NOT disable global user or affect Tenant B."""
    owner_a_token, _ = await _login(api_client, OWNER_A_EMAIL)
    cross_token, _ = await _login(api_client, CROSS_USER_EMAIL)

    # Confirm cross_user can access both Project A1 and Project B1
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
            headers={"Authorization": f"Bearer {cross_token}"},
        )
    ).status_code == 200
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}",
            headers={"Authorization": f"Bearer {cross_token}"},
        )
    ).status_code == 200

    # Look up cross_user revision in Tenant A and remove from Tenant A
    tm_resp = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/members",
        headers={"Authorization": f"Bearer {owner_a_token}"},
    )
    cross_tm = next(
        m for m in tm_resp.json()["data"]["items"] if UUID(m["user_id"]) == CROSS_USER_ID
    )
    del_tm = await api_client.delete(
        f"/api/v1/tenants/{TENANT_A_ID}/members/{CROSS_USER_ID}",
        headers={
            "Authorization": f"Bearer {owner_a_token}",
            "If-Match": f'"{cross_tm["revision"]}"',
        },
    )
    assert del_tm.status_code == 204

    # Tenant A & Project A1 immediately inaccessible, while Tenant B & Project B1 remain accessible!
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}",
            headers={"Authorization": f"Bearer {cross_token}"},
        )
    ).status_code == 404
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}",
            headers={"Authorization": f"Bearer {cross_token}"},
        )
    ).status_code == 200

    # Restore cross_user to Tenant A and Project A1
    assert (
        await api_client.put(
            f"/api/v1/tenants/{TENANT_A_ID}/members/{CROSS_USER_ID}",
            headers={"Authorization": f"Bearer {owner_a_token}", "If-None-Match": "*"},
            json={"role": "tenant_member", "status": "active"},
        )
    ).status_code == 200
    assert (
        await api_client.put(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/members/{CROSS_USER_ID}",
            headers={"Authorization": f"Bearer {owner_a_token}", "If-None-Match": "*"},
            json={"role": "analyst", "status": "active"},
        )
    ).status_code == 200


async def test_last_owner_protection_and_tenant_admin_without_project_audit_boundary(
    api_client: httpx.AsyncClient,
) -> None:
    """Protect last tenant_owner and block project audit for projectless tenant_admin."""
    owner_a_token, _ = await _login(api_client, OWNER_A_EMAIL)
    tadmin_token, _ = await _login(api_client, TADMIN_A_EMAIL)

    # Fetch owner revision
    tm_resp = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/members",
        headers={"Authorization": f"Bearer {owner_a_token}"},
    )
    owner_tm = next(
        m for m in tm_resp.json()["data"]["items"] if UUID(m["user_id"]) == OWNER_A_ID
    )

    # Attempt to delete sole tenant_owner -> 409 LAST_OWNER_PROTECTED
    del_owner = await api_client.delete(
        f"/api/v1/tenants/{TENANT_A_ID}/members/{OWNER_A_ID}",
        headers={
            "Authorization": f"Bearer {owner_a_token}",
            "If-Match": f'"{owner_tm["revision"]}"',
        },
    )
    assert del_owner.status_code == 409
    assert del_owner.json()["error"]["code"] == "LAST_OWNER_PROTECTED"

    # Projectless tenant_admin can list tenant projects & read tenant audit, but NOT project audit
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects",
            headers={"Authorization": f"Bearer {tadmin_token}"},
        )
    ).status_code == 200
    assert (
        await api_client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/audit-events",
            headers={"Authorization": f"Bearer {tadmin_token}"},
        )
    ).status_code == 200
    proj_audit = await api_client.get(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/audit-events",
        headers={"Authorization": f"Bearer {tadmin_token}"},
    )
    assert proj_audit.status_code == 403
    assert proj_audit.json()["error"]["code"] == "ACTION_FORBIDDEN"


async def test_platform_user_create_disable_and_lockout(api_client: httpx.AsyncClient) -> None:
    """Test platform_admin user creation, global disable revocation, and failed login lockout."""
    padmin_token, _ = await _login(api_client, PLATFORM_ADMIN_EMAIL)
    unique_email = f"temp-{uuid4().hex[:8]}@automind.demo"

    create_resp = await api_client.post(
        "/api/v1/platform/users",
        headers={"Authorization": f"Bearer {padmin_token}"},
        json={"email": unique_email, "username": "temp_user", "password": "TempPassword!9"},
    )
    assert create_resp.status_code == 201
    temp_uid = create_resp.json()["data"]["id"]
    temp_rev = create_resp.json()["data"]["revision"]

    try:
        # 5 wrong passwords trigger ACCOUNT_LOCKED
        for idx in range(5):
            bad = await api_client.post(
                "/api/v1/auth/login",
                json={"email": unique_email, "password": "wrong-password"},
            )
            if idx < 4:
                assert bad.status_code == 401
            else:
                assert bad.status_code == 403
                assert bad.json()["error"]["code"] == "ACCOUNT_LOCKED"

        # Platform admin globally disables temp_user
        dis_resp = await api_client.patch(
            f"/api/v1/platform/users/{temp_uid}",
            headers={"Authorization": f"Bearer {padmin_token}", "If-Match": f'"{temp_rev}"'},
            json={"status": "disabled"},
        )
        assert dis_resp.status_code == 200
        assert dis_resp.json()["data"]["status"] == "disabled"
    finally:
        settings = get_settings()
        mig_engine = create_engine(settings.migrator_database_url)
        async with mig_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.users WHERE id = :uid"),
                {"uid": UUID(temp_uid)},
            )
        await mig_engine.dispose()


async def test_create_project_idempotency_conflict_and_replay(
    api_client: httpx.AsyncClient,
) -> None:
    """Test tenant project creation idempotency replay and 409 conflict on parameter mismatch."""
    owner_token, _ = await _login(api_client, OWNER_A_EMAIL)
    idem_key = f"proj-idem-{uuid4().hex}"
    payload = {
        "name": "测试幂等临时项目",
        "description": "M1 idempotency test",
        "initial_admin_user_id": str(OWNER_A_ID),
    }

    r1 = await api_client.post(
        f"/api/v1/tenants/{TENANT_A_ID}/projects",
        headers={"Authorization": f"Bearer {owner_token}", "Idempotency-Key": idem_key},
        json=payload,
    )
    assert r1.status_code == 201
    created_pid = UUID(r1.json()["data"]["id"])

    try:
        # Same key + same params -> 200 replay same project id
        r2 = await api_client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects",
            headers={"Authorization": f"Bearer {owner_token}", "Idempotency-Key": idem_key},
            json=payload,
        )
        assert r2.status_code == 200
        assert UUID(r2.json()["data"]["id"]) == created_pid

        # Same key + different params -> 409 IDEMPOTENCY_CONFLICT
        r3 = await api_client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects",
            headers={"Authorization": f"Bearer {owner_token}", "Idempotency-Key": idem_key},
            json={**payload, "name": "篡改名称"},
        )
        assert r3.status_code == 409
        assert r3.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    finally:
        settings = get_settings()
        mig_engine = create_engine(settings.migrator_database_url)
        async with mig_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.projects WHERE id = :pid"),
                {"pid": created_pid},
            )
            await conn.execute(
                text("DELETE FROM public.idempotency_records WHERE idempotency_key = :ikey"),
                {"ikey": idem_key},
            )
        await mig_engine.dispose()
