"""Real PostgreSQL RLS flags, role privilege isolation, and row visibility integration tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.cli.main import (
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_A2_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m1_fixtures,
)
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork, create_engine, create_session_factory

ANALYST_1_ID = DEMO_USERS[4][0]
ANALYST_2_ID = DEMO_USERS[5][0]
TADMIN_A_ID = DEMO_USERS[2][0]

# Only Alembic metadata table is exempt from RLS
RLS_EXEMPT_TABLES = frozenset({"alembic_version"})


async def test_all_business_tables_have_enabled_and_forced_rls() -> None:
    """Assert every business table in public schema has ENABLE + FORCE ROW LEVEL SECURITY."""
    settings = get_settings()
    engine = create_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                        FROM pg_class AS c
                        JOIN pg_namespace AS n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relkind = 'r'
                        ORDER BY c.relname
                        """
                    )
                )
            ).mappings().all()

        assert len(rows) > 1
        for r in rows:
            name = str(r["relname"])
            if name in RLS_EXEMPT_TABLES:
                continue
            assert r["relrowsecurity"] is True, f"Table {name} missing ENABLE ROW LEVEL SECURITY"
            assert r["relforcerowsecurity"] is True, (
                f"Table {name} missing FORCE ROW LEVEL SECURITY"
            )
    finally:
        await engine.dispose()


async def test_runtime_role_privileges_and_append_only_audit() -> None:
    """Verify automind_api/worker lack superuser/bypassrls, audit is append-only, purge isolated."""
    settings = get_settings()
    await _seed_m1_fixtures()
    api_engine = create_engine(settings.database_url)
    worker_engine = create_engine(settings.worker_database_url)

    try:
        async with api_engine.connect() as conn:
            roles = (
                await conn.execute(
                    text(
                        "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles "
                        "WHERE rolname IN ("
                        "'automind_api', 'automind_worker', "
                        "'automind_definer', 'automind_analytics_ro'"
                        ")"
                    )
                )
            ).mappings().all()
            assert len(roles) == 4
            for r in roles:
                assert r["rolsuper"] is False
                assert r["rolbypassrls"] is False

        # automind_api must not execute worker-only purge function
        api_factory = create_session_factory(api_engine)
        async with ScopedUnitOfWork(api_factory, user_id=ANALYST_1_ID) as uow:
            with pytest.raises(DBAPIError):
                await uow.session.execute(text("SELECT * FROM public.app_execute_purge_batch(10)"))

        # automind_api cannot UPDATE or DELETE audit_events even when authorized
        async with ScopedUnitOfWork(
            api_factory,
            user_id=TADMIN_A_ID,
            tenant_id=TENANT_A_ID,
            audit_scope="tenant",
            tenant_audit_allowed=True,
        ) as uow:
            with pytest.raises((ProgrammingError, DBAPIError)):
                await uow.session.execute(text("DELETE FROM public.audit_events"))

        # automind_worker CAN execute purge batch and only receives counts
        worker_factory = create_session_factory(worker_engine)
        async with ScopedUnitOfWork(worker_factory) as uow:
            res = (
                await uow.session.execute(text("SELECT * FROM public.app_execute_purge_batch(10)"))
            ).mappings().one()
            assert "purged_idempotency_count" in res
            assert "purged_session_count" in res

        # automind_analytics_ro can only SELECT analytics views under strict RLS
        analytics_engine = create_engine(settings.analytics_database_url)
        try:
            analytics_factory = create_session_factory(analytics_engine)
            async with ScopedUnitOfWork(analytics_factory) as uow:
                empty_rows = (
                    await uow.session.execute(
                        text("SELECT count(*) FROM public.v_analytics_vehicle_inventory")
                    )
                ).scalar_one()
                assert empty_rows == 0

            async with ScopedUnitOfWork(
                analytics_factory,
                user_id=ANALYST_1_ID,
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
            ) as uow:
                scoped_rows = (
                    await uow.session.execute(
                        text("SELECT region FROM public.v_analytics_vehicle_inventory")
                    )
                ).scalars().all()
                assert "广州" not in scoped_rows

                with pytest.raises((ProgrammingError, DBAPIError)):
                    await uow.session.execute(text("SELECT id FROM public.users LIMIT 1"))
                with pytest.raises((ProgrammingError, DBAPIError)):
                    await uow.session.execute(text("SELECT id FROM public.documents LIMIT 1"))
                with pytest.raises((ProgrammingError, DBAPIError)):
                    await uow.session.execute(
                        text("DELETE FROM public.analytics_vehicle_inventory")
                    )
        finally:
            await analytics_engine.dispose()
    finally:
        await api_engine.dispose()
        await worker_engine.dispose()


async def test_rls_empty_context_pool_reuse_and_two_analysts_isolation() -> None:
    """Test empty context, pool reuse reset, and strict two-analyst / dual-branch isolation."""
    settings = get_settings()
    await _seed_m1_fixtures()
    api_engine = create_engine(settings.database_url)
    migrator_engine = create_engine(settings.migrator_database_url)
    api_factory = create_session_factory(api_engine)
    idem_key = f"rls-idem-{uuid4()}"
    tenant_audit_id = uuid4()
    project_audit_id = uuid4()

    try:
        # 1. Empty context sees 0 rows and cannot write business tables
        async with ScopedUnitOfWork(api_factory) as uow:
            t_count = (
                await uow.session.execute(text("SELECT count(*) FROM public.tenants"))
            ).scalar_one()
            p_count = (
                await uow.session.execute(text("SELECT count(*) FROM public.projects"))
            ).scalar_one()
            assert t_count == 0
            assert p_count == 0

            with pytest.raises(DBAPIError):
                await uow.session.execute(
                    text(
                        "INSERT INTO public.projects (tenant_id, name, status) "
                        "VALUES (:tid, 'bad', 'active')"
                    ),
                    {"tid": TENANT_A_ID},
                )

        # 2. Analyst 1 inserts an idempotency record in Project A1; Analyst 2 cannot see or alter it
        async with ScopedUnitOfWork(
            api_factory,
            user_id=ANALYST_1_ID,
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
        ) as uow:
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.idempotency_records (
                        scope_level, tenant_id, project_id, actor_id,
                        operation, resource_key, idempotency_key,
                        request_hash, state, expires_at
                    ) VALUES (
                        'project', :tid, :pid, :uid,
                        'test_op', 'docs', :ikey,
                        'abc123', 'completed', :exp
                    )
                    """
                ),
                {
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A1_ID,
                    "uid": ANALYST_1_ID,
                    "ikey": idem_key,
                    "exp": datetime.now(UTC) + timedelta(hours=1),
                },
            )

        # Same project, second analyst -> 0 visible rows
        async with ScopedUnitOfWork(
            api_factory,
            user_id=ANALYST_2_ID,
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
        ) as uow:
            visible = (
                await uow.session.execute(
                    text(
                        "SELECT count(*) FROM public.idempotency_records "
                        "WHERE idempotency_key = :ikey"
                    ),
                    {"ikey": idem_key},
                )
            ).scalar_one()
            assert visible == 0

        # Same analyst 1, wrong project (Project A2) -> 0 visible rows
        async with ScopedUnitOfWork(
            api_factory,
            user_id=ANALYST_1_ID,
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A2_ID,
        ) as uow:
            visible_wrong_proj = (
                await uow.session.execute(
                    text(
                        "SELECT count(*) FROM public.idempotency_records "
                        "WHERE idempotency_key = :ikey"
                    ),
                    {"ikey": idem_key},
                )
            ).scalar_one()
            assert visible_wrong_proj == 0

        # 3. Pool reuse verification: after scoped transaction, empty context still sees 0 rows
        async with ScopedUnitOfWork(api_factory) as uow:
            reused_count = (
                await uow.session.execute(
                    text("SELECT count(*) FROM public.idempotency_records")
                )
            ).scalar_one()
            assert reused_count == 0

        # 4. Dual-branch audit isolation in DB RLS
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        id, tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id
                    ) VALUES
                    (
                        :taid, :tid, NULL, :tadmin, 'tenant.test_event',
                        'tenant', :tid, 'succeeded', 'r1'
                    ),
                    (
                        :paid, :tid, :pid, :a1, 'project.test_event',
                        'project', :pid, 'succeeded', 'r2'
                    )
                    """
                ),
                {
                    "taid": tenant_audit_id,
                    "paid": project_audit_id,
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A1_ID,
                    "tadmin": TADMIN_A_ID,
                    "a1": ANALYST_1_ID,
                },
            )

        # Tenant audit branch sees ONLY tenant event (project_id IS NULL), never project event
        async with ScopedUnitOfWork(
            api_factory,
            user_id=TADMIN_A_ID,
            tenant_id=TENANT_A_ID,
            audit_scope="tenant",
            tenant_audit_allowed=True,
        ) as uow:
            ids = {
                UUID(str(r[0]))
                for r in (
                    await uow.session.execute(
                        text(
                            "SELECT id FROM public.audit_events WHERE id IN (:taid, :paid)"
                        ),
                        {"taid": tenant_audit_id, "paid": project_audit_id},
                    )
                ).all()
            }
            assert ids == {tenant_audit_id}

        # Tenant B cannot see Tenant A audit events
        async with ScopedUnitOfWork(
            api_factory,
            user_id=TADMIN_A_ID,
            tenant_id=TENANT_B_ID,
            audit_scope="tenant",
            tenant_audit_allowed=True,
        ) as uow:
            cross_ids = (
                await uow.session.execute(
                    text("SELECT id FROM public.audit_events WHERE id IN (:taid, :paid)"),
                    {"taid": tenant_audit_id, "paid": project_audit_id},
                )
            ).all()
            assert cross_ids == []
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.idempotency_records WHERE idempotency_key = :ikey"),
                {"ikey": idem_key},
            )
            await conn.execute(
                text("DELETE FROM public.audit_events WHERE id IN (:taid, :paid)"),
                {"taid": tenant_audit_id, "paid": project_audit_id},
            )
        await api_engine.dispose()
        await migrator_engine.dispose()
