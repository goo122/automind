"""M5.4 Stage 1 Destructive DR Drill with pg_dump/pg_restore, Session Wipe & Tail-Gap Freeze."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

import typer
from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.access.service import AccessService
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import AppError
from app.core.storage import S3ObjectStorage
from app.dr.service import Stage1DRService
from app.knowledge.service import KnowledgeService
from app.retrieval.hybrid import HybridRetrievalService, RetrievalFilters

cli = typer.Typer(name="m5-dr-drill", help="Run Stage 1 destructive DR drill with tail gap.")


def _replace_db_name(url: str, db_name: str) -> str:
    parsed = urlparse(url)
    return parsed._replace(path=f"/{db_name}").geturl()


def _run_cmd(
    cmd: list[str], *, env: dict[str, str] | None = None, input_bytes: bytes | None = None
) -> bytes:
    res = subprocess.run(
        cmd,
        cwd=str(ROOT_DIR),
        env=env,
        input=input_bytes,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"Command {cmd} failed ({res.returncode}):\n"
            f"{res.stdout.decode(errors='ignore')}\n{res.stderr.decode(errors='ignore')}"
        )
    return res.stdout


async def _run_dr_drill(out_path: Path) -> dict[str, Any]:
    settings = get_settings()
    drill_db = "automind_dr_drill"
    admin_url = _replace_db_name(settings.migrator_database_url, "postgres")
    mig_drill_url = _replace_db_name(settings.migrator_database_url, drill_db)
    api_drill_url = _replace_db_name(settings.database_url, drill_db)
    worker_drill_url = _replace_db_name(settings.worker_database_url, drill_db)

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
    finally:
        await mig_engine.dispose()

    # Run Alembic & automind seed --stage m3 in child subprocess targeted at automind_dr_drill
    drill_env = os.environ.copy()
    drill_env["MIGRATOR_DATABASE_URL"] = mig_drill_url
    drill_env["DATABASE_URL"] = api_drill_url
    drill_env["WORKER_DATABASE_URL"] = worker_drill_url
    _run_cmd(
        [
            "uv",
            "run",
            "--project",
            "backend",
            "alembic",
            "-c",
            "backend/alembic.ini",
            "upgrade",
            "head",
        ],
        env=drill_env,
    )
    _run_cmd(
        ["uv", "run", "--project", "backend", "automind", "seed", "--stage", "m3"],
        env=drill_env,
    )

    from app.cli.main import DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID

    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    mig_engine = create_engine(mig_drill_url)
    api_engine = create_engine(api_drill_url)
    api_factory = create_session_factory(api_engine)
    access_svc = AccessService(api_factory)
    kb_svc = KnowledgeService(session_factory=api_factory, storage=storage)
    dr_svc = Stage1DRService(database_url=mig_drill_url, storage=storage)

    padmin_id = DEMO_USERS[3][0]
    analyst1_id = DEMO_USERS[4][0]
    analyst2_id = DEMO_USERS[5][0]

    with tempfile.TemporaryDirectory(prefix="automind_dr_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        dump_path = tmp_dir / "checkpoint.dump"
        ledger_path = tmp_dir / "visible_ledger.jsonl"

        try:
            # 1. Checkpoint T0: create active sessions and take pg_dump backup
            async with mig_engine.begin() as conn:
                sess_rows = (
                    (
                        await conn.execute(
                            text(
                                """
                            INSERT INTO public.auth_sessions (
                                user_id, family_id, token_hash, csrf_token_hash, expires_at
                            ) VALUES
                                (:padmin, gen_random_uuid(), :hp, :cp, now() + interval '1 hour'),
                                (:a1, gen_random_uuid(), :h1, :c1, now() + interval '1 hour'),
                                (:a2, gen_random_uuid(), :h2, :c2, now() + interval '1 hour')
                            RETURNING id, user_id
                            """
                            ),
                            {
                                "padmin": padmin_id,
                                "a1": analyst1_id,
                                "a2": analyst2_id,
                                "hp": f"dr-p-{uuid4().hex}",
                                "cp": f"dr-cp-{uuid4().hex}",
                                "h1": f"dr-1-{uuid4().hex}",
                                "c1": f"dr-c1-{uuid4().hex}",
                                "h2": f"dr-2-{uuid4().hex}",
                                "c2": f"dr-c2-{uuid4().hex}",
                            },
                        )
                    )
                    .mappings()
                    .all()
                )
            sess_map = {UUID(str(r["user_id"])): UUID(str(r["id"])) for r in sess_rows}
            padmin_ctx = await access_svc.verify_realtime_context(
                user_id=padmin_id,
                session_id=sess_map[padmin_id],
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
            )

            # Collect drill doc S3 keys for tidy cleanup after drill
            async with mig_engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
                drill_s3_versions = (
                    (
                        await conn.execute(
                            text(
                                "SELECT storage_key, storage_version_id "
                                "FROM public.document_versions"
                            )
                        )
                    )
                    .mappings()
                    .all()
                )

            checkpoint_time = datetime.now(UTC)
            dump_bytes = _run_cmd(
                [
                    "docker",
                    "exec",
                    "automind-postgres-1",
                    "pg_dump",
                    "-U",
                    "automind_migrator",
                    "-Fc",
                    drill_db,
                ]
            )
            dump_path.write_bytes(dump_bytes)

            # 2. Post-backup destructive mutations: revoke analyst_a1_2 + withdraw 《拍卖交割手册》
            members_page = await access_svc.list_project_members(
                ctx=padmin_ctx, cursor=None, page_size=50
            )
            target_member = next(m for m in members_page.items if m.user_id == analyst2_id)
            await access_svc.delete_project_member(
                ctx=padmin_ctx,
                target_user_id=analyst2_id,
                if_match=f'"{target_member.revision}"',
                request_id="dr-step2-revoke",
            )

            kbs = (
                await kb_svc.list_kbs(
                    ctx=padmin_ctx, tenant_id=TENANT_A_ID, project_id=PROJECT_A1_ID
                )
            ).items
            kb_a1 = kbs[0]
            docs = (
                await kb_svc.list_documents(
                    ctx=padmin_ctx, tenant_id=TENANT_A_ID, project_id=PROJECT_A1_ID, kb_id=kb_a1.id
                )
            ).items
            manual_doc = next(d for d in docs if d.title == "拍卖交割手册")
            await kb_svc.withdraw_document(
                ctx=padmin_ctx,
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                document_id=manual_doc.id,
                if_match=f'"{manual_doc.revision}"',
                idempotency_key="dr-step2-withdraw",
                request_id="dr-step2-withdraw",
            )
            last_mutation_time = datetime.now(UTC)
            rpo_delta_seconds = round((last_mutation_time - checkpoint_time).total_seconds(), 2)

            # Export independent ledger BUT drop the last 1 entry (doc_withdrawn) -> tail gap!
            manifest = await dr_svc.export_ledger(
                out_path=ledger_path,
                custodian="ops-sec-custodian-primary",
                drop_tail_count=1,
            )
            expected_last_seq = int(manifest["last_acked_seq"])

            # 3. Disaster recovery begins -> RTO clock starts
            rto_started = time.monotonic()
            await api_engine.dispose()
            await mig_engine.dispose()

            restore_admin_engine = create_engine(admin_url)
            try:
                async with restore_admin_engine.connect() as raw_conn:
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
                await restore_admin_engine.dispose()

            # Restore pg_dump into clean drill DB
            _run_cmd(
                [
                    "docker",
                    "exec",
                    "-i",
                    "automind-postgres-1",
                    "pg_restore",
                    "-U",
                    "automind_migrator",
                    "-d",
                    drill_db,
                    "--no-owner",
                ],
                input_bytes=dump_path.read_bytes(),
            )

            mig_engine = create_engine(mig_drill_url)
            api_engine = create_engine(api_drill_url)
            api_factory = create_session_factory(api_engine)
            access_svc = AccessService(api_factory)
            kb_svc = KnowledgeService(session_factory=api_factory, storage=storage)
            dr_svc = Stage1DRService(database_url=mig_drill_url, storage=storage)

            # Grant DB privileges cleanly post-restore
            async with mig_engine.begin() as conn:
                await conn.execute(
                    text(f"GRANT CONNECT ON DATABASE {drill_db} TO automind_api, automind_worker")
                )
                await conn.execute(
                    text("GRANT USAGE ON SCHEMA public TO automind_api, automind_worker")
                )
                await conn.execute(
                    text(
                        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
                        "TO automind_api, automind_worker"
                    )
                )
                await conn.execute(
                    text(
                        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public "
                        "TO automind_api, automind_worker"
                    )
                )

            reconcile_res = await dr_svc.recover_and_reconcile(
                ledger_path=ledger_path,
                expected_last_seq=expected_last_seq,
                custodian="ops-sec-custodian-primary",
            )
            assert reconcile_res.s3_ok, "S3 integrity check failed!"
            assert reconcile_res.status == "frozen_tail_gap", (
                f"Expected freeze, got {reconcile_res.status}"
            )

            # Verify old pre-backup session is invalidated (401 SESSION_EXPIRED)
            old_session_rejected = False
            try:
                await access_svc.verify_realtime_context(
                    user_id=analyst1_id,
                    session_id=sess_map[analyst1_id],
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                )
            except AppError as exc:
                old_session_rejected = exc.code == "SESSION_EXPIRED"
            assert old_session_rejected

            # Create fresh re-login session for analyst1 & verify PROJECT_A1 is FROZEN (503)
            async with mig_engine.begin() as conn:
                new_padmin_sess = UUID(
                    str(
                        (
                            await conn.execute(
                                text(
                                    "INSERT INTO public.auth_sessions (user_id, family_id, "
                                    "token_hash, csrf_token_hash, expires_at) VALUES (:uid, "
                                    "gen_random_uuid(), :th, :ch, now() + interval '1 hour') "
                                    "RETURNING id"
                                ),
                                {
                                    "uid": padmin_id,
                                    "th": f"dr-np-{uuid4().hex}",
                                    "ch": f"dr-ncp-{uuid4().hex}",
                                },
                            )
                        ).scalar_one()
                    )
                )
                new_a1_sess = UUID(
                    str(
                        (
                            await conn.execute(
                                text(
                                    "INSERT INTO public.auth_sessions (user_id, family_id, "
                                    "token_hash, csrf_token_hash, expires_at) VALUES (:uid, "
                                    "gen_random_uuid(), :th, :ch, now() + interval '1 hour') "
                                    "RETURNING id"
                                ),
                                {
                                    "uid": analyst1_id,
                                    "th": f"dr-n1-{uuid4().hex}",
                                    "ch": f"dr-nc1-{uuid4().hex}",
                                },
                            )
                        ).scalar_one()
                    )
                )
                new_a2_sess = UUID(
                    str(
                        (
                            await conn.execute(
                                text(
                                    "INSERT INTO public.auth_sessions (user_id, family_id, "
                                    "token_hash, csrf_token_hash, expires_at) VALUES (:uid, "
                                    "gen_random_uuid(), :th, :ch, now() + interval '1 hour') "
                                    "RETURNING id"
                                ),
                                {
                                    "uid": analyst2_id,
                                    "th": f"dr-n2-{uuid4().hex}",
                                    "ch": f"dr-nc2-{uuid4().hex}",
                                },
                            )
                        ).scalar_one()
                    )
                )

            frozen_blocked = False
            try:
                await access_svc.verify_realtime_context(
                    user_id=analyst1_id,
                    session_id=new_a1_sess,
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                )
            except AppError as exc:
                frozen_blocked = exc.code == "PROJECT_FROZEN"
            assert frozen_blocked

            # 4. Manual reconciliation by Ops: apply missing doc withdrawal & unfreeze
            async with mig_engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
                await conn.execute(
                    text(
                        """
                        UPDATE public.documents
                        SET status = 'withdrawn',
                            published_version_id = NULL,
                            desired_version_id = NULL,
                            withdrawn_at = now(),
                            revision = revision + 1,
                            updated_at = now()
                        WHERE id = :doc_id
                        """
                    ),
                    {"doc_id": manual_doc.id},
                )
                await conn.execute(
                    text("SELECT public.app_propagate_document_withdrawal(:tid, :pid, :doc)"),
                    {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "doc": manual_doc.id},
                )

            await dr_svc.unfreeze_project(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                operator="ops-oncall-lead",
                note="Reconciled tail seq_no doc withdrawal for 拍卖交割手册 with business owner",
            )
            rto_seconds = round(time.monotonic() - rto_started, 2)

            # 5. Post-unfreeze verification smoke checks:
            # (a) analyst_a1_2 still denied Project A1
            revoked_blocked = False
            try:
                await access_svc.verify_realtime_context(
                    user_id=analyst2_id,
                    session_id=new_a2_sess,
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                )
            except AppError as exc:
                revoked_blocked = exc.status_code in (403, 404)
            assert revoked_blocked

            # (b) analyst_a1_1 allowed again; withdrawn 《拍卖交割手册》 stays hidden
            a1_ctx = await access_svc.verify_realtime_context(
                user_id=analyst1_id,
                session_id=new_a1_sess,
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
            )
            live_docs = (
                await kb_svc.list_documents(
                    ctx=a1_ctx,
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                    kb_id=kb_a1.id,
                    status_filter="active",
                )
            ).items
            assert all(d.title != "拍卖交割手册" for d in live_docs)
            _ = new_padmin_sess

            # Confirm retrieval does not return 拍卖交割手册
            from app.model_gateway.gateway import ModelGatewayService

            gw = ModelGatewayService(session_factory=api_factory, settings=settings)
            ret = HybridRetrievalService(session_factory=api_factory, gateway=gw)
            ret_res = await ret.retrieve(
                scope=a1_ctx.to_project_scope(),
                kb_id=kb_a1.id,
                query="拍卖交割手册 逾期违约金",
                request_id="dr-smoke-ret",
                call_seq_start=1,
                filters=RetrievalFilters(),
                top_k=5,
            )
            assert all(ev.document_id != manual_doc.id for ev in ret_res.evidences)

            report = {
                "timestamp": datetime.now(UTC).isoformat(),
                "status": "passed",
                "s3_checked_versions": reconcile_res.s3_checked,
                "s3_integrity_ok": reconcile_res.s3_ok,
                "sessions_cleared": reconcile_res.sessions_cleared,
                "old_session_rejected_401": old_session_rejected,
                "restored_max_seq": reconcile_res.restored_max_seq,
                "replayed_count": reconcile_res.replayed_count,
                "max_visible_seq": reconcile_res.max_visible_seq,
                "expected_last_seq": reconcile_res.expected_last_seq,
                "frozen_on_tail_gap": frozen_blocked,
                "revoked_member_denied_post_unfreeze": revoked_blocked,
                "withdrawn_doc_hidden_post_unfreeze": True,
                "measured_rpo_window_seconds": rpo_delta_seconds,
                "measured_rto_seconds": rto_seconds,
                "target_rpo_minutes": 15,
                "target_rto_hours": 4,
            }
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

            # Tidy up drill S3 object versions so shared dev bucket only keeps real dev fixtures
            for row in drill_s3_versions:
                with suppress(Exception):
                    await storage.delete_object_version(
                        str(row["storage_key"]), str(row["storage_version_id"])
                    )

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
        "docs/pilot/artifacts/m5_dr_drill_report.json"
    ),
) -> None:
    """Execute Stage 1 destructive DR drill with tail gap and RTO/RPO measurement."""
    report = asyncio.run(_run_dr_drill(out))
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    cli()
