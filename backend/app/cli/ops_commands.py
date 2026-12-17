"""Operational CLI sub-apps (`dr`, `model`, `identity`) and cleanup helpers."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
from sqlalchemy import text

from app.cli.seed_fixtures import (
    PLATFORM_ADMIN_ID,
    PROJECT_A1_ID,
    TENANT_A_ID,
    _seed_demo_model_access,
)
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.core.security import normalize_email
from app.core.storage import S3ObjectStorage
from app.dr.service import Stage1DRService
from app.model_gateway.adapters import register_adapters
from app.model_gateway.gateway import ModelGatewayService

dr_app = typer.Typer(name="dr", help="Stage 1 disaster recovery ledger & freeze operations.")


@dr_app.command("export-ledger")
def dr_export_ledger(
    out: Annotated[Path, typer.Option("--out")] = Path("dr_ledger.jsonl"),
    custodian: Annotated[str, typer.Option("--custodian")] = "ops-sec-custodian",
    drop_tail: Annotated[int, typer.Option("--drop-tail")] = 0,
) -> None:
    """Export security change ledger JSONL + custodian manifest."""
    settings = get_settings()
    svc = Stage1DRService(database_url=settings.migrator_database_url)
    manifest = asyncio.run(
        svc.export_ledger(out_path=out, custodian=custodian, drop_tail_count=drop_tail)
    )
    typer.echo(json.dumps(manifest, ensure_ascii=False, indent=2))


@dr_app.command("verify-s3")
def dr_verify_s3() -> None:
    """Verify S3 (storage_key, storage_version_id) and SHA-256 integrity across active versions."""
    settings = get_settings()
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    svc = Stage1DRService(database_url=settings.migrator_database_url, storage=storage)
    res = asyncio.run(svc.verify_s3_integrity())
    typer.echo(
        json.dumps(
            {
                "ok": res.ok,
                "checked_versions": res.checked_versions,
                "mismatched_versions": res.mismatched_versions,
                "missing_objects": res.missing_objects,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not res.ok:
        raise typer.Exit(code=1)


@dr_app.command("reconcile")
def dr_reconcile(
    ledger: Annotated[Path, typer.Option("--ledger")],
    expected_last_seq: Annotated[int, typer.Option("--expected-last-seq")],
    custodian: Annotated[str, typer.Option("--custodian")] = "ops-sec-custodian",
) -> None:
    """Verify S3 integrity, wipe auth_sessions, replay ledger, and freeze projects on tail gap."""
    settings = get_settings()
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    svc = Stage1DRService(database_url=settings.migrator_database_url, storage=storage)
    res = asyncio.run(
        svc.recover_and_reconcile(
            ledger_path=ledger,
            expected_last_seq=expected_last_seq,
            custodian=custodian,
        )
    )
    typer.echo(
        json.dumps(
            {
                "status": res.status,
                "sessions_cleared": res.sessions_cleared,
                "stale_jobs_reset": res.stale_jobs_reset,
                "restored_max_seq": res.restored_max_seq,
                "replayed_count": res.replayed_count,
                "max_visible_seq": res.max_visible_seq,
                "expected_last_seq": res.expected_last_seq,
                "frozen_projects": res.frozen_projects,
                "s3_checked": res.s3_checked,
                "s3_ok": res.s3_ok,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@dr_app.command("unfreeze")
def dr_unfreeze(
    tenant_id: Annotated[UUID, typer.Option("--tenant-id")],
    project_id: Annotated[UUID, typer.Option("--project-id")],
    operator: Annotated[str, typer.Option("--operator")] = "ops-oncall",
    note: Annotated[
        str, typer.Option("--note")
    ] = "Manually reconciled with IdP and business owner",
) -> None:
    """Unfreeze a project after manual DR tail-gap reconciliation."""
    settings = get_settings()
    svc = Stage1DRService(database_url=settings.migrator_database_url)
    res = asyncio.run(
        svc.unfreeze_project(
            tenant_id=tenant_id,
            project_id=project_id,
            operator=operator,
            note=note,
        )
    )
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


model_app = typer.Typer(name="model", help="Manage and probe real LLM/embedding model bindings.")


@model_app.command("prepare-demo")
def model_prepare_demo() -> None:
    """Fill missing model grants and today's UTC budget for seeded development tenants."""
    settings = get_settings()
    if settings.app_env != "development":
        raise typer.BadParameter("Demo model preparation requires APP_ENV=development")

    budget_date = datetime.now(UTC).date()

    async def _run() -> None:
        engine = create_engine(settings.migrator_database_url)
        try:
            async with engine.begin() as conn:
                await _seed_demo_model_access(conn, budget_date)
        finally:
            await engine.dispose()

    asyncio.run(_run())
    typer.echo(json.dumps({"status": "ok", "budget_date": budget_date.isoformat()}))


@model_app.command("list")
def model_list() -> None:
    """List registered model profiles."""
    settings = get_settings()

    async def _run() -> list[dict[str, object]]:
        engine = create_engine(settings.migrator_database_url)
        try:
            async with engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT id, name, provider, model_revision, model_type,
                                   endpoint_class, base_url, credential_ref,
                                   data_region, enabled
                            FROM public.model_profiles
                            ORDER BY model_type, name
                            """
                        )
                    )
                ).mappings().all()
            return [
                {
                    "id": str(r["id"]),
                    "name": str(r["name"]),
                    "provider": str(r["provider"]),
                    "model_revision": str(r["model_revision"]),
                    "model_type": str(r["model_type"]),
                    "endpoint_class": str(r["endpoint_class"]),
                    "base_url": str(r["base_url"]),
                    "credential_ref": str(r["credential_ref"]),
                    "data_region": str(r["data_region"]),
                    "enabled": bool(r["enabled"]),
                }
                for r in rows
            ]
        finally:
            await engine.dispose()

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@model_app.command("bind-chat")
def model_bind_chat(
    profile: Annotated[str, typer.Option("--profile")] = "deepseek-chat",
    tenant_id: Annotated[UUID, typer.Option("--tenant-id")] = TENANT_A_ID,
    project_id: Annotated[UUID, typer.Option("--project-id")] = PROJECT_A1_ID,
) -> None:
    """Bind a project's chat_profile_id to a model profile by name or UUID."""
    settings = get_settings()

    async def _run() -> dict[str, object]:
        engine = create_engine(settings.migrator_database_url)
        try:
            async with engine.begin() as conn:
                try:
                    target_uuid: UUID | None = UUID(profile)
                except ValueError:
                    target_uuid = None

                if target_uuid is not None:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT id, name, model_type "
                                "FROM public.model_profiles WHERE id = :id"
                            ),
                            {"id": target_uuid},
                        )
                    ).mappings().first()
                else:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT id, name, model_type FROM public.model_profiles "
                                "WHERE name = :name"
                            ),
                            {"name": profile},
                        )
                    ).mappings().first()
                if row is None or str(row["model_type"]) != "chat":
                    raise typer.BadParameter(f"Valid chat model profile not found: {profile}")

                profile_id = UUID(str(row["id"]))
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.tenant_model_grants (
                            tenant_id, profile_id, allowed_data_class, allowed_regions, enabled
                        ) VALUES (
                            :tid, :pid, 'confidential',
                            ARRAY['cn-local', 'cn-deepseek']::text[], true
                        )
                        ON CONFLICT (tenant_id, profile_id) DO UPDATE
                        SET enabled = true
                        """
                    ),
                    {"tid": tenant_id, "pid": profile_id},
                )
                await conn.execute(
                    text(
                        """
                        UPDATE public.project_ai_settings
                        SET chat_profile_id = :chat_pid,
                            revision = revision + 1,
                            updated_at = now()
                        WHERE tenant_id = :tid AND project_id = :proj_id
                        """
                    ),
                    {"tid": tenant_id, "proj_id": project_id, "chat_pid": profile_id},
                )
                return {
                    "status": "ok",
                    "tenant_id": str(tenant_id),
                    "project_id": str(project_id),
                    "chat_profile_id": str(profile_id),
                    "chat_profile_name": str(row["name"]),
                }
        finally:
            await engine.dispose()

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@model_app.command("probe")
def model_probe(
    profile: Annotated[str, typer.Option("--profile")] = "deepseek-chat",
) -> None:
    """Run synthetic connectivity probe against a registered model profile."""
    from app.access.service import VerifiedContext

    settings = get_settings()
    register_adapters()

    async def _run() -> dict[str, object]:
        engine = create_engine(settings.database_url)
        factory = create_session_factory(engine)
        try:
            async with factory() as session:
                await session.execute(
                    text("SELECT set_config('app.is_platform_admin', 'true', true)")
                )
                try:
                    target_uuid: UUID | None = UUID(profile)
                except ValueError:
                    target_uuid = None

                if target_uuid is not None:
                    pid_val = (
                        await session.execute(
                            text("SELECT id FROM public.model_profiles WHERE id = :id"),
                            {"id": target_uuid},
                        )
                    ).scalar_one_or_none()
                else:
                    pid_val = (
                        await session.execute(
                            text("SELECT id FROM public.model_profiles WHERE name = :name"),
                            {"name": profile},
                        )
                    ).scalar_one_or_none()
            if pid_val is None:
                raise typer.BadParameter(f"Model profile not found: {profile}")

            svc = ModelGatewayService(factory, settings=settings)
            ctx = VerifiedContext(
                user_id=PLATFORM_ADMIN_ID,
                session_id=UUID("01930000-0000-7000-8000-000000000099"),
                email="platform.admin@automind.demo",
                username="platform_admin",
                is_platform_admin=True,
                tenant_id=None,
                tenant_role=None,
                project_id=None,
                project_role=None,
                permissions=frozenset({"platform:probe"}),
            )
            res = await svc.test_model_profile(ctx=ctx, profile_id=UUID(str(pid_val)))
            return res.model_dump(mode="json")
        finally:
            await engine.dispose()

    out = asyncio.run(_run())
    typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
    if not out.get("ok"):
        raise typer.Exit(code=1)


identity_app = typer.Typer(
    name="identity",
    help="Bind enterprise OIDC identities to AutoMind users.",
)


@identity_app.command("bind-oidc")
def identity_bind_oidc(
    email: Annotated[str, typer.Option("--email")],
    issuer: Annotated[str, typer.Option("--issuer")],
    subject: Annotated[str, typer.Option("--subject")],
) -> None:
    """Bind an enterprise OIDC (issuer, subject) to an existing active user by email."""
    settings = get_settings()
    email_norm = normalize_email(email)

    async def _run() -> dict[str, object]:
        engine = create_engine(settings.migrator_database_url)
        try:
            async with engine.begin() as conn:
                user_row = (
                    await conn.execute(
                        text("SELECT id, email_norm FROM public.users WHERE email_norm = :em"),
                        {"em": email_norm},
                    )
                ).mappings().first()
                if user_row is None:
                    raise typer.BadParameter(f"User not found: {email_norm}")
                uid = UUID(str(user_row["id"]))
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.user_identities (
                            user_id, provider, issuer, subject, password_hash, status
                        ) VALUES (
                            :uid, 'oidc', :iss, :sub, '', 'active'
                        )
                        ON CONFLICT (provider, issuer, subject) DO UPDATE
                        SET user_id = EXCLUDED.user_id,
                            status = 'active'
                        """
                    ),
                    {"uid": uid, "iss": issuer.strip(), "sub": subject.strip()},
                )
                return {
                    "status": "ok",
                    "user_id": str(uid),
                    "email": str(user_row["email_norm"]),
                    "provider": "oidc",
                    "issuer": issuer.strip(),
                    "subject": subject.strip(),
                }
        finally:
            await engine.dispose()

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


_SYNTHETIC_KB_PATTERN = r"^(qa-sec|xdim|purge|timeout|lease|race|fmt|m7-sse)-"


async def cleanup_synthetic_test_kbs(database_url: str) -> int:
    """Delete leftover synthetic test KBs in FK-safe order without touching business KBs."""
    engine = create_engine(database_url)
    try:
        async with engine.begin() as conn:
            kb_rows = (
                await conn.execute(
                    text("SELECT id FROM public.knowledge_bases WHERE name ~ :pat"),
                    {"pat": _SYNTHETIC_KB_PATTERN},
                )
            ).all()
            kb_ids = [UUID(str(r[0])) for r in kb_rows]
            if not kb_ids:
                return 0

            params = {"kb_ids": kb_ids}
            await conn.execute(
                text(
                    "DELETE FROM public.ocr_review_tasks "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text("DELETE FROM public.conversations WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.document_processing_jobs "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.document_chunks WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.index_rebuilds WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.purge_tasks "
                    "WHERE document_id IN ("
                    "SELECT id FROM public.documents WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                    ")"
                ),
                params,
            )
            await conn.execute(
                text(
                    "UPDATE public.documents "
                    "SET desired_version_id = NULL, published_version_id = NULL "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "UPDATE public.knowledge_bases SET active_generation_id = NULL "
                    "WHERE id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.document_builds "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.document_versions "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text("DELETE FROM public.documents WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"),
                params,
            )
            await conn.execute(
                text(
                    "DELETE FROM public.index_generations "
                    "WHERE kb_id = ANY(CAST(:kb_ids AS uuid[]))"
                ),
                params,
            )
            await conn.execute(
                text("DELETE FROM public.knowledge_bases WHERE id = ANY(CAST(:kb_ids AS uuid[]))"),
                params,
            )
            return len(kb_ids)
    finally:
        await engine.dispose()
