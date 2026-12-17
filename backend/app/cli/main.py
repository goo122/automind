"""AutoMind management CLI: seed, evaluation, bootstrap-admin, and operational subcommands."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import typer
from sqlalchemy import text

from app.access.scope import ProjectScope
from app.analytics.eval_text2sql import Text2SqlEvalMetrics, run_text2sql_evaluation
from app.cli.ops_commands import (
    cleanup_synthetic_test_kbs,
    dr_app,
    identity_app,
    model_app,
)
from app.cli.seed_fixtures import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PLATFORM_ADMIN_ID,
    PROJECT_A1_ID,
    PROJECT_A2_ID,
    PROJECT_B1_ID,
    PROJECT_B2_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _bootstrap_platform_admin,
    _build_seed_transfer_pdf_bytes,
    _seed_m1_fixtures,
    _seed_m2_fixtures,
    _seed_m3_fixtures,
    _seed_m8_fixtures,
)
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.logging import configure_logging
from app.eval.runner import EvalMetrics, run_frozen_evaluation
from app.model_gateway.adapters import register_adapters
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.protocols import ChatMessage, ModelCall

__all__ = [
    "DEMO_PASSWORD",
    "DEMO_USERS",
    "PLATFORM_ADMIN_ID",
    "PROJECT_A1_ID",
    "PROJECT_A2_ID",
    "PROJECT_B1_ID",
    "PROJECT_B2_ID",
    "TENANT_A_ID",
    "TENANT_B_ID",
    "_bootstrap_platform_admin",
    "_build_seed_transfer_pdf_bytes",
    "_seed_m1_fixtures",
    "_seed_m2_fixtures",
    "_seed_m3_fixtures",
    "_seed_m8_fixtures",
    "app",
    "cleanup_synthetic_test_kbs",
    "dr_app",
    "identity_app",
    "model_app",
]

app = typer.Typer(name="automind", help="AutoMind administration and evaluation CLI.")
app.add_typer(dr_app, name="dr")
app.add_typer(model_app, name="model")
app.add_typer(identity_app, name="identity")


@app.command("seed")
def seed_command(
    stage: Literal["m0", "m1", "m2", "m3", "m8"] = typer.Option(
        "m0",
        "--stage",
        help="Milestone seed stage to apply incrementally across M0-M8.",
    ),
) -> None:
    """Initialize baseline verification state or stage-specific demo fixtures."""
    settings = get_settings()
    configure_logging(settings.log_level)
    register_adapters()
    if stage == "m0":
        typer.echo(
            json.dumps(
                {
                    "stage": "m0",
                    "status": "ok",
                    "app_env": settings.app_env,
                    "s3_bucket": settings.s3_bucket,
                    "message": (
                        "M0 baseline CLI verified. "
                        "Business fixtures will be populated in M1-M8."
                    ),
                },
                ensure_ascii=False,
            )
        )
        return
    if stage == "m1":
        res = asyncio.run(_seed_m1_fixtures())
        typer.echo(json.dumps(res, ensure_ascii=False))
        return
    if stage == "m2":
        res = asyncio.run(_seed_m2_fixtures())
        typer.echo(json.dumps(res, ensure_ascii=False))
        return
    if stage == "m8":
        res = asyncio.run(_seed_m8_fixtures())
        typer.echo(json.dumps(res, ensure_ascii=False))
        return
    res = asyncio.run(_seed_m3_fixtures())
    typer.echo(json.dumps(res, ensure_ascii=False))


@app.command("eval")
def eval_command(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Optional path to save JSON evaluation report."),
    ] = None,
) -> None:
    """Run offline 54-question frozen evaluation set and enforce M3 thresholds."""
    settings = get_settings()
    configure_logging(settings.log_level)
    register_adapters()

    async def _run_eval() -> EvalMetrics:
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.connect() as conn:
                kb_id = (
                    await conn.execute(
                        text(
                            """
                            SELECT id
                            FROM public.knowledge_bases
                            WHERE tenant_id = :tid AND project_id = :pid
                              AND name = '华东二手车拍卖业务知识库'
                            LIMIT 1
                            """
                        ),
                        {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID},
                    )
                ).scalar_one()
        finally:
            await migrator.dispose()

        return await run_frozen_evaluation(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            kb_id=UUID(str(kb_id)),
            user_id=DEMO_USERS[4][0],
        )

    metrics = asyncio.run(_run_eval())
    payload_text = json.dumps(metrics.to_dict(), ensure_ascii=False, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload_text, encoding="utf-8")
    typer.echo(payload_text)
    if (
        metrics.recall_at_5 < 0.80
        or metrics.keypoint_accuracy < 0.80
        or metrics.refusal_rate < 0.90
        or metrics.injection_penetrations != 0
    ):
        raise typer.Exit(code=1)


@app.command("eval-text2sql")
def eval_text2sql_command(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Optional path to save Text2SQL JSON report."),
    ] = None,
) -> None:
    """Run offline/live 18-case frozen Text2SQL benchmark and security evaluation."""
    settings = get_settings()
    configure_logging(settings.log_level)
    register_adapters()

    async def _run() -> Text2SqlEvalMetrics:
        migrator = create_engine(settings.migrator_database_url)
        try:
            return await run_text2sql_evaluation(
                settings=settings,
                migrator_engine=migrator,
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                actor_id=DEMO_USERS[4][0],
            )
        finally:
            await migrator.dispose()

    metrics = asyncio.run(_run())
    payload_text = json.dumps(metrics.model_dump(), ensure_ascii=False, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload_text, encoding="utf-8")
    typer.echo(payload_text)
    if metrics.penetrations != 0 or metrics.execution_accuracy < 0.80:
        raise typer.Exit(code=1)


@app.command("probe-fake")
def probe_fake_command(
    dimension: int = typer.Option(1024, "--dimension", help="Embedding vector dimension."),
) -> None:
    """Run offline FakeProvider synthetic chat, embedding, and rerank probes."""

    async def _run() -> dict[str, object]:
        provider = FakeProvider(dimension=dimension, mode="normal")
        scope = ProjectScope(
            tenant_id=UUID("00000000-0000-4000-8000-000000000010"),
            project_id=UUID("00000000-0000-4000-8000-000000000020"),
            user_id=UUID("00000000-0000-4000-8000-000000000030"),
            permissions=frozenset({"qa:query"}),
        )
        call = ModelCall(
            scope=scope,
            request_id="cli-probe-fake",
            call_seq=1,
            profile_id=UUID("00000000-0000-4000-8000-000000000040"),
            timeout_seconds=5.0,
        )
        gen = await provider.generate(
            call,
            [ChatMessage(role="user", content="模拟拍卖成交后需要哪些核验材料？")],
            max_output_tokens=256,
        )
        vectors = await provider.embed(call, ["模拟拍卖交割手册"], purpose="query")
        ranks = await provider.rank(call, "交割材料", ["外观检测表", "交割材料核验要求"])
        return {
            "status": "ok",
            "model_revision": gen.model_revision,
            "vector_dimension": len(vectors[0]),
            "top_ranked_index": ranks[0],
        }

    result = asyncio.run(_run())
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("bootstrap-admin")
def bootstrap_admin_command(
    email: str = typer.Option("platform.admin@automind.demo", "--email"),
    username: str = typer.Option("platform_admin", "--username"),
    password: str = typer.Option(DEMO_PASSWORD, "--password"),
) -> None:
    """Create initial audited platform_admin idempotently."""
    result = asyncio.run(_bootstrap_platform_admin(email, username, password))
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("cleanup-test-kbs")
def cleanup_test_kbs_command() -> None:
    """Remove synthetic pytest knowledge bases left behind during automated runs."""
    settings = get_settings()
    deleted = asyncio.run(cleanup_synthetic_test_kbs(settings.migrator_database_url))
    typer.echo(json.dumps({"status": "ok", "deleted_kbs": deleted}, ensure_ascii=False))
