"""M5.3 Zero-Downtime Expand Upgrade and Rollback Compatibility Drill."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import uuid4

import typer
from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.core.db import create_engine

cli = typer.Typer(name="m5-upgrade-drill", help="Run zero-downtime Expand & rollback drill.")


def _replace_db_name(url: str, db_name: str) -> str:
    parsed = urlparse(url)
    return parsed._replace(path=f"/{db_name}").geturl()


def _run_alembic(db_url: str, target_rev: str, command: str) -> None:
    env = os.environ.copy()
    env["MIGRATOR_DATABASE_URL"] = db_url
    res = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            "backend",
            "alembic",
            "-c",
            "backend/alembic.ini",
            command,
            target_rev,
        ],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"alembic {command} {target_rev} failed:\n{res.stdout}\n{res.stderr}")


async def _run_drill(out_path: Path) -> dict[str, Any]:
    settings = get_settings()
    drill_db = "automind_staging_drill"
    admin_url = _replace_db_name(settings.migrator_database_url, "postgres")
    mig_drill_url = _replace_db_name(settings.migrator_database_url, drill_db)
    api_drill_url = _replace_db_name(settings.database_url, drill_db)

    admin_engine = create_engine(admin_url)
    try:
        async with admin_engine.connect() as raw_conn:
            ac = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
            await ac.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": drill_db},
            )
            await ac.execute(text(f"DROP DATABASE IF EXISTS {drill_db}"))
            await ac.execute(text(f"CREATE DATABASE {drill_db} OWNER automind_migrator"))
    finally:
        await admin_engine.dispose()

    mig_engine = create_engine(mig_drill_url)
    api_engine = create_engine(api_drill_url)
    try:
        async with mig_engine.begin() as conn:
            await conn.execute(
                text(f"GRANT CONNECT ON DATABASE {drill_db} TO automind_api, automind_worker")
            )
            await conn.execute(
                text("GRANT USAGE ON SCHEMA public TO automind_api, automind_worker")
            )
            await conn.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE automind_migrator IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES "
                    "TO automind_api, automind_worker"
                )
            )
            await conn.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE automind_migrator IN SCHEMA public "
                    "GRANT USAGE, SELECT ON SEQUENCES TO automind_api, automind_worker"
                )
            )

        # 1. Migrate isolated staging DB to pre-M5 revision (0005) and insert baseline rows
        _run_alembic(mig_drill_url, "0005_m3_crossdim_indexes", "upgrade")

        tenant_id = uuid4()
        project_id = uuid4()
        user_id = uuid4()
        async with mig_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO public.users (id, email_norm, username, status) "
                    "VALUES (:uid, 'staging@automind.demo', 'staging_user', 'active')"
                ),
                {"uid": user_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO public.tenants (id, slug, name, status) "
                    "VALUES (:tid, 'staging-tenant', 'Staging Auto', 'active')"
                ),
                {"tid": tenant_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO public.tenant_memberships (tenant_id, user_id, role, status) "
                    "VALUES (:tid, :uid, 'tenant_owner', 'active')"
                ),
                {"tid": tenant_id, "uid": user_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO public.projects (id, tenant_id, name, description, status) "
                    "VALUES (:pid, :tid, 'Staging Project', 'Pre-expand project', 'active')"
                ),
                {"pid": project_id, "tid": tenant_id},
            )

        # 2. Run continuous 0005-era traffic while upgrading online to 0006
        stop_traffic = False
        traffic_ops = 0
        traffic_failures = 0

        async def _old_app_traffic() -> None:
            nonlocal traffic_ops, traffic_failures
            while not stop_traffic:
                try:
                    async with api_engine.begin() as conn:
                        await conn.execute(
                            text("SELECT set_config('app.tenant_id', :tid, true)"),
                            {"tid": str(tenant_id)},
                        )
                        await conn.execute(
                            text("SELECT set_config('app.project_id', :pid, true)"),
                            {"pid": str(project_id)},
                        )
                        await conn.execute(
                            text("SELECT set_config('app.user_id', :uid, true)"),
                            {"uid": str(user_id)},
                        )
                        row = (
                            await conn.execute(
                                text(
                                    "SELECT id, name, status FROM public.projects "
                                    "WHERE tenant_id = :tid AND id = :pid"
                                ),
                                {"tid": tenant_id, "pid": project_id},
                            )
                        ).first()
                        assert row is not None
                        await conn.execute(
                            text(
                                "SELECT public.app_record_security_event("
                                ":tid, :pid, :uid, 'staging.heartbeat', 'project', :pid, "
                                "'succeeded', :rid, '{}'::jsonb)"
                            ),
                            {
                                "tid": tenant_id,
                                "pid": project_id,
                                "uid": user_id,
                                "rid": f"hb-{traffic_ops}",
                            },
                        )
                        traffic_ops += 1
                except Exception:  # noqa: BLE001
                    traffic_failures += 1
                await asyncio.sleep(0.02)

        t_up_start = time.monotonic()
        traffic_task = asyncio.create_task(_old_app_traffic())
        await asyncio.sleep(0.3)
        await asyncio.to_thread(_run_alembic, mig_drill_url, "0006_m5_dr_freeze_ledger", "upgrade")
        upgrade_elapsed = round(time.monotonic() - t_up_start, 3)
        await asyncio.sleep(0.3)
        stop_traffic = True
        await traffic_task

        # 3. Verify 0006 objects work and old 0005-version app works against 0006 (rollback window)
        async with api_engine.begin() as conn:
            seq = (
                await conn.execute(
                    text(
                        "SELECT public.app_record_security_ledger("
                        ":tid, :pid, 'member_revoked', :uid, :uid, '{}'::jsonb)"
                    ),
                    {"tid": tenant_id, "pid": project_id, "uid": user_id},
                )
            ).scalar_one()
            assert int(seq) >= 1
            snap = (
                (await conn.execute(text("SELECT * FROM public.app_metrics_snapshot()")))
                .mappings()
                .first()
            )
            assert snap is not None

        # Simulate rolled-back 0005 image reading & writing projects without maintenance_note
        rollback_ops = 0
        rollback_failures = 0
        for _ in range(10):
            try:
                async with api_engine.begin() as conn:
                    await conn.execute(
                        text("SELECT set_config('app.tenant_id', :tid, true)"),
                        {"tid": str(tenant_id)},
                    )
                    await conn.execute(
                        text("SELECT set_config('app.user_id', :uid, true)"),
                        {"uid": str(user_id)},
                    )
                    await conn.execute(
                        text(
                            "UPDATE public.projects SET description = 'Rolled-back old code write' "
                            "WHERE id = :pid"
                        ),
                        {"pid": project_id},
                    )
                    row = (
                        (
                            await conn.execute(
                                text(
                                    "SELECT id, name, description "
                                    "FROM public.projects WHERE id = :pid"
                                ),
                                {"pid": project_id},
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert row["description"] == "Rolled-back old code write"
                    rollback_ops += 1
            except Exception:  # noqa: BLE001
                rollback_failures += 1

        # 4. Also verify full schema downgrade 0006 -> 0005 and re-upgrade 0005 -> 0006
        _run_alembic(mig_drill_url, "0005_m3_crossdim_indexes", "downgrade")
        _run_alembic(mig_drill_url, "0006_m5_dr_freeze_ledger", "upgrade")

        report = {
            "timestamp": datetime.now(UTC).isoformat(),
            "status": "passed" if (traffic_failures == 0 and rollback_failures == 0) else "failed",
            "expand_upgrade_seconds": upgrade_elapsed,
            "live_traffic_during_upgrade": {
                "ops_completed": traffic_ops,
                "failed_ops": traffic_failures,
            },
            "rollback_old_app_against_0006_schema": {
                "ops_completed": rollback_ops,
                "failed_ops": rollback_failures,
            },
            "reversible_alembic_downgrade_and_reupgrade": "ok",
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        await api_engine.dispose()
        await mig_engine.dispose()
        cleanup_engine = create_engine(admin_url)
        try:
            async with cleanup_engine.connect() as raw_conn:
                ac = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
                await ac.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": drill_db},
                )
                await ac.execute(text(f"DROP DATABASE IF EXISTS {drill_db}"))
        finally:
            await cleanup_engine.dispose()


@cli.command()
def main(
    out: Annotated[Path, typer.Option("--out")] = Path(
        "docs/pilot/artifacts/m5_upgrade_rollback_report.json"
    ),
) -> None:
    """Execute zero-downtime Expand upgrade and rollback verification drill."""
    report = asyncio.run(_run_drill(out))
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "passed":
        raise typer.Exit(code=1)


if __name__ == "__main__":
    cli()
