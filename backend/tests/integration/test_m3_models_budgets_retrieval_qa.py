"""Integration tests for M3 gateways, hard budgets, cross-dim rebuilds, and guarded QA."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app.access.permissions import PERM_PROJECT_KB_READ, PERM_PROJECT_QA_QUERY
from app.access.scope import ProjectScope
from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    TENANT_A_ID,
    _seed_m1_fixtures,
    _seed_m2_fixtures,
)
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import AppError
from app.core.storage import S3ObjectStorage
from app.ingestion.processor import IngestionWorker
from app.ingestion.rebuild import RebuildWorker
from app.knowledge.protocols import NoopMalwareScanner
from app.main import create_app
from app.model_gateway.adapters import (
    DeepSeekAdapter,
    OllamaAdapter,
    OpenAICompatibleAdapter,
    QwenAdapter,
    validate_endpoint_url,
)
from app.model_gateway.budget import ConcurrencySlotManager, HardBudgetManager
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import (
    DEFAULT_CHAT_PROFILE_ID,
    DEFAULT_EMBED_1024_PROFILE_ID,
    DEFAULT_EMBED_1536_PROFILE_ID,
    DEFAULT_EMBED_3072_PROFILE_ID,
    DEFAULT_RERANK_PROFILE_ID,
    ModelGatewayService,
)
from app.model_gateway.protocols import ChatMessage, GatewayError, ModelCall
from app.retrieval.hybrid import HybridRetrievalService

TADMIN_A_EMAIL = DEMO_USERS[2][1]
PADMIN_A1_EMAIL = DEMO_USERS[3][1]
ANALYST_A1_1_EMAIL = DEMO_USERS[4][1]
ANALYST_A1_2_EMAIL = DEMO_USERS[5][1]
OPERATOR_A1_EMAIL = DEMO_USERS[6][1]
PLATFORM_ADMIN_EMAIL = DEMO_USERS[0][1]

SPACE_1024_ID = UUID("01930000-0000-7000-8000-000000000901")
SPACE_1536_ID = UUID("01930000-0000-7000-8000-000000000902")
SPACE_3072_ID = UUID("01930000-0000-7000-8000-000000000903")


@asynccontextmanager
async def _m3_client(
    settings: Settings,
    *,
    fake_overrides: dict[str, FakeProvider] | None = None,
) -> AsyncIterator[tuple[httpx.AsyncClient, S3ObjectStorage, Any, Any, Any]]:
    app = create_app(settings)
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    await storage.ensure_versioned_bucket()
    api_engine = create_engine(settings.database_url)
    worker_engine = create_engine(settings.worker_database_url)
    api_factory = create_session_factory(api_engine)
    worker_factory = create_session_factory(worker_engine)
    app.state.db_engine = api_engine
    app.state.s3_storage = storage
    if fake_overrides is not None:
        app.state.model_gateway_service = ModelGatewayService(
            session_factory=api_factory,
            settings=settings,
            fake_overrides=fake_overrides,
        )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            yield client, storage, api_factory, worker_factory, app
    finally:
        await api_engine.dispose()
        await worker_engine.dispose()


async def _login(client: httpx.AsyncClient, email: str, password: str = DEMO_PASSWORD) -> str:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["data"]["access_token"])


def _auth(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


async def _ensure_m3_grants_and_budget(settings: Settings) -> None:
    migrator = create_engine(settings.migrator_database_url)
    today = datetime.now(UTC).date()
    try:
        async with migrator.begin() as conn:
            for pid in (
                DEFAULT_CHAT_PROFILE_ID,
                DEFAULT_EMBED_1024_PROFILE_ID,
                DEFAULT_RERANK_PROFILE_ID,
                DEFAULT_EMBED_1536_PROFILE_ID,
                DEFAULT_EMBED_3072_PROFILE_ID,
            ):
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.tenant_model_grants (
                            tenant_id, profile_id, allowed_data_class,
                            allowed_regions, enabled
                        ) VALUES (
                            :tid, :pid, 'confidential', ARRAY['cn-local']::text[], true
                        )
                        ON CONFLICT (tenant_id, profile_id) DO UPDATE
                        SET enabled = true, allowed_data_class = 'confidential'
                        """
                    ),
                    {"tid": TENANT_A_ID, "pid": pid},
                )
            await conn.execute(
                text(
                    """
                    INSERT INTO public.project_ai_settings (
                        tenant_id, project_id, chat_profile_id, embedding_profile_id,
                        reranker_profile_id
                    ) VALUES (:tid, :project, :chat, :embedding, :rerank)
                    ON CONFLICT (tenant_id, project_id) DO NOTHING
                    """
                ),
                {
                    "tid": TENANT_A_ID,
                    "project": PROJECT_A1_ID,
                    "chat": DEFAULT_CHAT_PROFILE_ID,
                    "embedding": DEFAULT_EMBED_1024_PROFILE_ID,
                    "rerank": DEFAULT_RERANK_PROFILE_ID,
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO public.tenant_daily_budgets (
                        tenant_id, budget_date, limit_tokens, limit_cost_micro
                    ) VALUES (
                        :tid, :bdate, 20000000, 200000000
                    )
                    ON CONFLICT (tenant_id, budget_date) DO UPDATE
                    SET limit_tokens = 20000000,
                        limit_cost_micro = 200000000,
                        updated_at = now()
                    """
                ),
                {"tid": TENANT_A_ID, "bdate": today},
            )
    finally:
        await migrator.dispose()


async def test_online_slot_recovers_after_short_contention() -> None:
    engine = create_engine(get_settings().database_url)
    slots = ConcurrencySlotManager(create_session_factory(engine))

    async def take(holder: str) -> int:
        return await slots.acquire(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            pool_type="qa_online",
            max_slots=1,
            holder_id=holder,
        )

    async def release(holder: str, slot: int) -> None:
        await slots.release(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            pool_type="qa_online",
            holder_id=holder,
            slot_no=slot,
        )

    try:
        first = await take("first")
        waiter = asyncio.create_task(take("waiting"))
        await asyncio.sleep(0.04)
        await release("first", first)
        second = await waiter
        await release("waiting", second)
        assert second == first
    finally:
        await engine.dispose()


async def test_hard_budget_concurrency_timeout_unknown_reconcile_and_slots() -> None:
    """Verify two concurrent calls racing for last budget slice, unknown/reconcile, and slots."""
    settings = get_settings()
    await _seed_m1_fixtures()
    await _ensure_m3_grants_and_budget(settings)

    api_engine = create_engine(settings.database_url)
    migrator = create_engine(settings.migrator_database_url)
    api_factory = create_session_factory(api_engine)
    today = datetime.now(UTC).date()
    scope = ProjectScope(
        tenant_id=TENANT_A_ID,
        project_id=PROJECT_A1_ID,
        user_id=DEMO_USERS[4][0],
        permissions=frozenset({PERM_PROJECT_KB_READ, PERM_PROJECT_QA_QUERY}),
    )

    try:
        # Restrict Tenant A budget cleanly so exactly 1 reservation (ceil ~120 tokens) fits
        async with migrator.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        """
                        SELECT spent_tokens, reserved_tokens, spent_cost_micro, reserved_cost_micro
                        FROM public.tenant_daily_budgets
                        WHERE tenant_id = :tid AND budget_date = :bdate
                        """
                    ),
                    {"tid": TENANT_A_ID, "bdate": today},
                )
            ).mappings().one()
            tight_tok = int(row["spent_tokens"]) + int(row["reserved_tokens"]) + 180
            tight_cost = int(row["spent_cost_micro"]) + int(row["reserved_cost_micro"]) + 600
            await conn.execute(
                text(
                    """
                    UPDATE public.tenant_daily_budgets
                    SET limit_tokens = :lt, limit_cost_micro = :lc
                    WHERE tenant_id = :tid AND budget_date = :bdate
                    """
                ),
                {"tid": TENANT_A_ID, "bdate": today, "lt": tight_tok, "lc": tight_cost},
            )

        gw_slow = ModelGatewayService(
            session_factory=api_factory,
            settings=settings,
            fake_overrides={"chat": FakeProvider(mode="slow", slow_delay_seconds=0.15)},
        )
        r1, r2 = await asyncio.gather(
            gw_slow.generate_chat(
                scope=scope,
                profile_id=DEFAULT_CHAT_PROFILE_ID,
                request_id=f"race-1-{uuid4().hex[:6]}",
                call_seq=1,
                messages=[ChatMessage(role="user", content="test one")],
                max_output_tokens=60,
            ),
            gw_slow.generate_chat(
                scope=scope,
                profile_id=DEFAULT_CHAT_PROFILE_ID,
                request_id=f"race-2-{uuid4().hex[:6]}",
                call_seq=1,
                messages=[ChatMessage(role="user", content="test two")],
                max_output_tokens=60,
            ),
            return_exceptions=True,
        )
        successes = [x for x in (r1, r2) if not isinstance(x, BaseException)]
        failures = [x for x in (r1, r2) if isinstance(x, BaseException)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], AppError)
        assert failures[0].status_code == 429
        assert failures[0].code == "QUOTA_EXCEEDED"

        # Restore limit to test timeout -> unknown -> reconcile & settle idempotency
        async with migrator.begin() as conn:
            await conn.execute(
                text(
                    """
                    UPDATE public.tenant_daily_budgets
                    SET limit_tokens = 20000000, limit_cost_micro = 200000000
                    WHERE tenant_id = :tid AND budget_date = :bdate
                    """
                ),
                {"tid": TENANT_A_ID, "bdate": today},
            )

        gw_timeout = ModelGatewayService(
            session_factory=api_factory,
            settings=settings,
            fake_overrides={"chat": FakeProvider(mode="timeout")},
        )
        req_timeout = f"to-{uuid4().hex[:8]}"
        with pytest.raises(AppError) as exc_to:
            await gw_timeout.generate_chat(
                scope=scope,
                profile_id=DEFAULT_CHAT_PROFILE_ID,
                request_id=req_timeout,
                call_seq=1,
                messages=[ChatMessage(role="user", content="timeout probe")],
                max_output_tokens=50,
            )
        assert exc_to.value.status_code == 504

        async with migrator.connect() as conn:
            mcr = (
                await conn.execute(
                    text(
                        """
                        SELECT id, status, reserved_tokens
                        FROM public.model_call_records
                        WHERE tenant_id = :tid AND project_id = :pid AND request_id = :rid
                        """
                    ),
                    {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "rid": req_timeout},
                )
            ).mappings().one()
            assert mcr["status"] == "unknown"
            assert int(mcr["reserved_tokens"]) > 0
            rec_id = UUID(str(mcr["id"]))

        budget_mgr = HardBudgetManager(api_factory)
        assert (
            await budget_mgr.reconcile_unknown(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                call_record_id=rec_id,
                actual_tokens=0,
                actual_cost_micro=0,
            )
            is True
        )
        # Re-settling an already reconciled/settled record must remain idempotent with 1 event
        assert (
            await budget_mgr.settle(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                call_record_id=rec_id,
                actual_tokens=999,
                actual_cost_micro=999,
            )
            is True
        )
        async with migrator.connect() as conn:
            mcr_after = (
                await conn.execute(
                    text(
                        "SELECT status, settled_tokens "
                        "FROM public.model_call_records WHERE id = :id"
                    ),
                    {"id": rec_id},
                )
            ).mappings().one()
            assert mcr_after["status"] == "released"
            assert int(mcr_after["settled_tokens"]) == 0

        # Concurrency slots limit = 1 -> second concurrent acquire returns 429 RATE_LIMITED
        slots = ConcurrencySlotManager(api_factory)
        slot_no = await slots.acquire(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            pool_type="qa_online",
            max_slots=1,
            holder_id="holder-1",
            lease_seconds=30,
        )
        try:
            with pytest.raises(AppError) as exc_slot:
                await slots.acquire(
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                    pool_type="qa_online",
                    max_slots=1,
                    holder_id="holder-2",
                    lease_seconds=30,
                )
            assert exc_slot.value.status_code == 429
            assert exc_slot.value.code == "RATE_LIMITED"
            assert exc_slot.value.details == {"reason": "tenant_slots", "pool": "qa_online"}
            assert exc_slot.value.headers == {"Retry-After": "1"}
        finally:
            await slots.release(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                pool_type="qa_online",
                slot_no=slot_no,
                holder_id="holder-1",
            )
    finally:
        async with migrator.begin() as conn:
            await conn.execute(
                text(
                    """
                    UPDATE public.tenant_daily_budgets
                    SET limit_tokens = 20000000, limit_cost_micro = 200000000
                    WHERE tenant_id = :tid AND budget_date = :bdate
                    """
                ),
                {"tid": TENANT_A_ID, "bdate": today},
            )
        await api_engine.dispose()
        await migrator.dispose()


async def test_adapters_ssrf_redirects_and_outbound_policy() -> None:
    """Verify SSRF validation, 3xx block, 4 HTTP adapters, and governance endpoints."""
    with pytest.raises(GatewayError):
        validate_endpoint_url("https://127.0.0.1/v1", endpoint_class="cloud_public")
    with pytest.raises(GatewayError):
        validate_endpoint_url("https://10.0.0.8:11434", endpoint_class="cloud_public")
    with pytest.raises(GatewayError):
        validate_endpoint_url("http://192.168.1.5:11434", endpoint_class="intranet")
    with pytest.raises(GatewayError):
        validate_endpoint_url("https://api.example.com", endpoint_class="custom_blocked")
    assert (
        validate_endpoint_url(
            "http://10.0.0.5:11434",
            endpoint_class="intranet",
            allowed_intranet_hosts=["10.0.0.5:11434"],
        )
        == "http://10.0.0.5:11434"
    )

    redirect_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(302, headers={"Location": "https://evil.invalid"})
        )
    )
    redirect_adapter = OpenAICompatibleAdapter(
        base_url="https://api.deepseek.com/v1",
        api_key="k",
        model_name="deepseek-chat",
        endpoint_class="cloud_public",
        client=redirect_client,
    )
    call = ModelCall(
        scope=ProjectScope(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            user_id=DEMO_USERS[4][0],
            permissions=frozenset({"qa:query"}),
        ),
        request_id="req-redir",
        call_seq=1,
        profile_id=DEFAULT_CHAT_PROFILE_ID,
        timeout_seconds=3.0,
    )
    with pytest.raises(GatewayError) as exc_redir:
        await redirect_adapter.generate(call, [ChatMessage(role="user", content="hi")], 32)
    assert exc_redir.value.code == "OUTBOUND_POLICY_DENIED"
    await redirect_client.aclose()

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "model": "ds-v3",
                    "choices": [{"message": {"content": '{"status":"answered"}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.5, 0.5]}]})
        if request.url.path.endswith("/rerank"):
            return httpx.Response(
                200, json={"results": [{"index": 1, "relevance_score": 0.9}]}
            )
        if request.url.path.endswith("/api/chat"):
            return httpx.Response(
                200,
                json={
                    "model": "qwen2.5:14b",
                    "message": {"content": "ok"},
                    "prompt_eval_count": 7,
                    "eval_count": 3,
                },
            )
        return httpx.Response(200, json={"embeddings": [[0.2, 0.8]]})

    ok_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler))
    ds = DeepSeekAdapter(
        base_url="https://api.deepseek.com/v1",
        api_key="k",
        model_name="ds-v3",
        endpoint_class="cloud_public",
        client=ok_client,
    )
    qw = QwenAdapter(
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="k",
        model_name="qwen-plus",
        endpoint_class="cloud_public",
        client=ok_client,
    )
    ol = OllamaAdapter(
        base_url="http://10.0.0.5:11434",
        api_key="",
        model_name="qwen2.5:14b",
        endpoint_class="intranet",
        allowed_intranet_hosts=["10.0.0.5:11434"],
        client=ok_client,
    )
    ds_gen = await ds.generate(call, [ChatMessage(role="user", content="hi")], 32)
    assert ds_gen.input_tokens == 10
    assert (await qw.rank(call, "q", ["a", "b"])) == [1]
    ol_gen = await ol.generate(call, [ChatMessage(role="user", content="hi")], 32)
    assert ol_gen.output_tokens == 3
    assert (await ol.embed(call, ["hi"], purpose="query")) == [[0.2, 0.8]]
    await ok_client.aclose()

    settings = get_settings()
    await _seed_m1_fixtures()
    await _ensure_m3_grants_and_budget(settings)
    async with _m3_client(settings) as (client, _st, api_factory, _wf, _app):
        platform_tok = await _login(client, PLATFORM_ADMIN_EMAIL)
        tadmin_tok = await _login(client, TADMIN_A_EMAIL)
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_1_EMAIL)

        r_probe_ok = await client.post(
            f"/api/v1/platform/model-profiles/{DEFAULT_CHAT_PROFILE_ID}/test",
            headers=_auth(platform_tok),
        )
        assert r_probe_ok.status_code == 200
        assert r_probe_ok.json()["data"]["ok"] is True

        r_probe_deny = await client.post(
            f"/api/v1/platform/model-profiles/{DEFAULT_CHAT_PROFILE_ID}/test",
            headers=_auth(analyst_tok),
        )
        assert r_probe_deny.status_code == 403

        base_p = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        r_profs = await client.get(f"{base_p}/model-profiles", headers=_auth(analyst_tok))
        assert r_profs.status_code == 200
        assert len(r_profs.json()["data"]) >= 3

        r_cur = await client.get(f"{base_p}/ai-settings", headers=_auth(padmin_tok))
        rev = r_cur.json()["data"]["revision"]
        # Ungranted random UUID rejected with 403 OUTBOUND_POLICY_DENIED
        r_bad_grant = await client.put(
            f"{base_p}/ai-settings",
            headers=_auth(padmin_tok, **{"If-Match": f'"{rev}"'}),
            json={
                "chat_profile_id": str(uuid4()),
                "embedding_profile_id": str(DEFAULT_EMBED_1024_PROFILE_ID),
                "reranker_profile_id": str(DEFAULT_RERANK_PROFILE_ID),
            },
        )
        assert r_bad_grant.status_code == 403

        r_usage = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/usage-summary",
            headers=_auth(tadmin_tok),
        )
        assert r_usage.status_code == 200

        # Verify outbound classification block on confidential query when project max is internal
        gw = ModelGatewayService(session_factory=api_factory, settings=settings)
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        """
                        UPDATE public.tenant_model_grants
                        SET allowed_data_class = 'public'
                        WHERE tenant_id = :tid AND profile_id = :pid
                        """
                    ),
                    {"tid": TENANT_A_ID, "pid": DEFAULT_CHAT_PROFILE_ID},
                )
            with pytest.raises(AppError) as exc_out:
                await gw.authorize_and_resolve_profile(
                    tenant_id=TENANT_A_ID,
                    project_id=PROJECT_A1_ID,
                    profile_id=DEFAULT_CHAT_PROFILE_ID,
                    expected_type="chat",
                    data_class="confidential",
                )
            assert exc_out.value.status_code == 403
            assert exc_out.value.code == "OUTBOUND_POLICY_DENIED"
        finally:
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        """
                        UPDATE public.tenant_model_grants
                        SET allowed_data_class = 'confidential'
                        WHERE tenant_id = :tid AND profile_id = :pid
                        """
                    ),
                    {"tid": TENANT_A_ID, "pid": DEFAULT_CHAT_PROFILE_ID},
                )
            await migrator.dispose()


async def test_cross_dimension_shadow_rebuild_switch_back_and_explain() -> None:
    """Test 1024->1536 & 3072 halfvec rebuilds, concurrent upload/withdraw, switch-back, EXPLAIN."""
    settings = get_settings()
    await _seed_m1_fixtures()
    await _ensure_m3_grants_and_budget(settings)

    async with _m3_client(settings) as (client, storage, api_factory, worker_factory, _app):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_1_EMAIL)

        base_p = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        r_kb = await client.post(
            f"{base_p}/knowledge-bases",
            headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"name": f"xdim-{uuid4().hex[:8]}", "description": "cross-dim test"},
        )
        assert r_kb.status_code == 201
        kb_id = r_kb.json()["data"]["id"]
        gen1_id = UUID(r_kb.json()["data"]["active_generation_id"])

        # Upload & publish Doc A v1 + Doc B v1 in initial 1024-dim gen1
        r_a = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={
                "file": (
                    "am_x9.md",
                    b"# AM-X9 Specs\n\nAX9-ENG-100 v1 power 200kW.\n",
                    "text/markdown",
                )
            },
        )
        doc_a_id = r_a.json()["data"]["document"]["id"]
        r_b = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("doc_b.md", b"# Doc B\n\nTemporary rules.\n", "text/markdown")},
        )
        doc_b_id = r_b.json()["data"]["document"]["id"]

        ingest_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        while await ingest_worker.process_next_job(worker_id="xdim-w"):
            pass

        # Enqueue shadow rebuild to 1536-dim; duplicate request must hit 409 REBUILD_IN_PROGRESS
        r_rb1 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/index-rebuilds",
            headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"action": "rebuild", "embedding_space_id": str(SPACE_1536_ID)},
        )
        assert r_rb1.status_code == 202
        gen2_id = UUID(r_rb1.json()["data"]["target_generation_id"])

        r_rb_dup = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/index-rebuilds",
            headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"action": "rebuild", "embedding_space_id": str(SPACE_1536_ID)},
        )
        assert r_rb_dup.status_code == 409
        assert r_rb_dup.json()["error"]["code"] == "REBUILD_IN_PROGRESS"

        # Before RebuildWorker runs: upload & publish Doc A v2 AND withdraw Doc B concurrently!
        doc_a_rev = (
            await client.get(f"{base_p}/documents/{doc_a_id}", headers=_auth(analyst_tok))
        ).json()["data"]["revision"]
        await client.post(
            f"{base_p}/documents/{doc_a_id}/versions",
            headers=_auth(
                operator_tok, **{"If-Match": f'"{doc_a_rev}"', "Idempotency-Key": uuid4().hex}
            ),
            files={
                "file": (
                    "am_x9.md",
                    b"# AM-X9 Specs v2\n\nAX9-ENG-200 v2 upgraded 260kW battery.\n",
                    "text/markdown",
                )
            },
        )
        while await ingest_worker.process_next_job(worker_id="xdim-w"):
            pass

        doc_b_rev = (
            await client.get(f"{base_p}/documents/{doc_b_id}", headers=_auth(analyst_tok))
        ).json()["data"]["revision"]
        r_del_b = await client.delete(
            f"{base_p}/documents/{doc_b_id}",
            headers=_auth(padmin_tok, **{"If-Match": f'"{doc_b_rev}"'}),
        )
        assert r_del_b.status_code == 204

        rebuild_worker = RebuildWorker(session_factory=worker_factory, storage=storage)
        assert await rebuild_worker.process_next_rebuild(worker_id="rb-1") is True

        r_kb_after = await client.get(
            f"{base_p}/knowledge-bases/{kb_id}", headers=_auth(analyst_tok)
        )
        assert UUID(r_kb_after.json()["data"]["active_generation_id"]) == gen2_id

        # Query in 1536-dim generation must return Doc A v2 ("AX9-ENG-200")
        r_q_1536 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/query",
            headers=_auth(analyst_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": "AX9-ENG-200 v2 power是多少？"},
        )
        assert r_q_1536.status_code == 200
        assert r_q_1536.json()["data"]["status"] == "active"
        assert "260kW" in r_q_1536.json()["data"]["answer"]

        # Verify EXPLAIN plan uses idx_chunks_hnsw_space_1536 via asyncpg
        gw = ModelGatewayService(session_factory=api_factory, settings=settings)
        ret = HybridRetrievalService(session_factory=api_factory, gateway=gw)
        plan_1536 = "\n".join(
            await ret.explain_vector_query_plan(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                kb_id=UUID(kb_id),
                generation_id=gen2_id,
                space_id=SPACE_1536_ID,
                dimension=1536,
            )
        )
        assert "idx_chunks_hnsw_space_1536" in plan_1536

        # Rebuild to 3072-dim halfvec and verify EXPLAIN plan uses idx_chunks_halfvec_space_3072
        r_rb_3072 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/index-rebuilds",
            headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"action": "rebuild", "embedding_space_id": str(SPACE_3072_ID)},
        )
        assert r_rb_3072.status_code == 202
        gen3_id = UUID(r_rb_3072.json()["data"]["target_generation_id"])
        assert await rebuild_worker.process_next_rebuild(worker_id="rb-2") is True

        r_q_3072 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/query",
            headers=_auth(analyst_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": "AX9-ENG-200 v2 power是多少？"},
        )
        assert r_q_3072.status_code == 200
        assert "260kW" in r_q_3072.json()["data"]["answer"]

        plan_3072 = "\n".join(
            await ret.explain_vector_query_plan(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                kb_id=UUID(kb_id),
                generation_id=gen3_id,
                space_id=SPACE_3072_ID,
                dimension=3072,
            )
        )
        assert "idx_chunks_halfvec_space_3072" in plan_3072

        # One-click switch-back to gen1 (1024-dim): catches up Doc A v2 automatically!
        r_sb = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/index-rebuilds",
            headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"action": "switch_back", "target_generation_id": str(gen1_id)},
        )
        assert r_sb.status_code == 202
        assert await rebuild_worker.process_next_rebuild(worker_id="rb-3") is True
        r_kb_back = await client.get(
            f"{base_p}/knowledge-bases/{kb_id}", headers=_auth(analyst_tok)
        )
        assert UUID(r_kb_back.json()["data"]["active_generation_id"]) == gen1_id
        r_q_back = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/query",
            headers=_auth(analyst_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": "AX9-ENG-200 v2 power是多少？"},
        )
        assert r_q_back.status_code == 200
        assert "260kW" in r_q_back.json()["data"]["answer"]


async def test_qa_guard_revocation_isolation_withdrawal_and_zero_body_logs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify hallucination block, rerank fallback, mid-flight revoke, privacy, withdrawal, logs."""
    settings = get_settings()
    await _seed_m2_fixtures()
    await _ensure_m3_grants_and_budget(settings)

    # 1. Reranker fallback + hallucination block + zero-body telemetry log check
    async with _m3_client(
        settings,
        fake_overrides={
            "reranker": FakeProvider(mode="timeout"),
            "chat": FakeProvider(mode="normal"),
        },
    ) as (client, storage, _af, worker_factory, _app):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst1_tok = await _login(client, ANALYST_A1_1_EMAIL)
        analyst2_tok = await _login(client, ANALYST_A1_2_EMAIL)

        base_p = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        kb_id = (
            await client.post(
                f"{base_p}/knowledge-bases",
                headers=_auth(padmin_tok, **{"Idempotency-Key": uuid4().hex}),
                json={"name": f"qa-sec-{uuid4().hex[:8]}", "description": "qa guard kb"},
            )
        ).json()["data"]["id"]

        r_doc1 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={
                "file": (
                    "manual_q.md",
                    b"# AM-Q7 Manual\n\nAM-Q7 requires 3 workdays and 900 RMB penalty.\n\n"
                    b"# AM-Q7 Extra\n\nExtra detail about AM-Q7 deposit 5000 RMB.\n",
                    "text/markdown",
                )
            },
            data={"tags": "AM-Q7,manual", "category": "operations"},
        )
        doc1_id = r_doc1.json()["data"]["document"]["id"]

        # Upload second doc so len(evidences) > 1 triggers reranker timeout fallback cleanly!
        await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={
                "file": (
                    "manual_q2.md",
                    b"# AM-Q7 FAQ\n\nAM-Q7 contact hotline 400-111-2222.\n",
                    "text/markdown",
                )
            },
            data={"tags": "AM-Q7,faq", "category": "operations"},
        )
        ingest_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        while await ingest_worker.process_next_job(worker_id="qa-sec-w"):
            pass

        sentinel_q = "AM-Q7 workdays penalty SECRET_LOG_PROBE_7711?"
        capsys.readouterr()
        r_turn1 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/query",
            headers=_auth(analyst1_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": sentinel_q, "filters": {"category": "operations"}},
        )
        assert r_turn1.status_code == 200
        d1 = r_turn1.json()["data"]
        assert d1["status"] == "active"
        assert d1["degraded_mode"] == "reranker_fallback_rrf"
        conv_id = d1["conversation_id"]

        # Follow-up turn 2 builds rewrite_dependency_message_ids -> turn 1
        r_turn2 = await client.post(
            f"{base_p}/knowledge-bases/{kb_id}/query",
            headers=_auth(analyst1_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": "What about its penalty?", "conversation_id": conv_id},
        )
        assert r_turn2.status_code == 200

        # Analyst 2 in SAME project cannot read Analyst 1's private conversation (404)
        r_a2_read = await client.get(
            f"{base_p}/knowledge-bases/{kb_id}/conversations/{conv_id}/messages",
            headers=_auth(analyst2_tok),
        )
        assert r_a2_read.status_code == 404

        # Verify zero plaintext question/answer leakage in stdout structlog telemetry
        joined_logs = capsys.readouterr().out
        assert "SECRET_LOG_PROBE_7711" not in joined_logs
        assert "900 RMB penalty" not in joined_logs
        assert "qa_query_completed" in joined_logs

        # Withdraw doc1 -> both turn 1 & derived turn 2 immediately become source_withdrawn!
        doc1_rev = (
            await client.get(f"{base_p}/documents/{doc1_id}", headers=_auth(analyst1_tok))
        ).json()["data"]["revision"]
        r_del = await client.delete(
            f"{base_p}/documents/{doc1_id}",
            headers=_auth(padmin_tok, **{"If-Match": f'"{doc1_rev}"'}),
        )
        assert r_del.status_code == 204

        r_msgs = await client.get(
            f"{base_p}/knowledge-bases/{kb_id}/conversations/{conv_id}/messages",
            headers=_auth(analyst1_tok),
        )
        assert r_msgs.status_code == 200
        assistant_msgs = [
            m for m in r_msgs.json()["data"]["items"] if m["role"] == "assistant"
        ]
        assert len(assistant_msgs) == 2
        for am in assistant_msgs:
            assert am["status"] == "source_withdrawn"
            assert am["content"] is None
            assert am["citations"] == []

    # 2. Hallucinated citation (E999) + slow-model mid-flight revocation
    async with _m3_client(
        settings,
        fake_overrides={"chat": FakeProvider(mode="hallucinated_citation")},
    ) as (client_hal, _st, _af, _wf, _app):
        analyst1_tok = await _login(client_hal, ANALYST_A1_1_EMAIL)
        # Re-use seeded Project A1 KB containing "AM-X7"
        r_kbs = await client_hal.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/knowledge-bases",
            headers=_auth(analyst1_tok),
        )
        seeded_kb = next(
            k["id"]
            for k in r_kbs.json()["data"]["items"]
            if k["name"] == "华东二手车拍卖业务知识库"
        )
        r_hal = await client_hal.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/knowledge-bases/{seeded_kb}/query",
            headers=_auth(analyst1_tok, **{"Idempotency-Key": uuid4().hex}),
            json={"question": "AM-X7 2026款前驱动电机总成料号是什么？"},
        )
        assert r_hal.status_code == 200
        assert r_hal.json()["data"]["status"] == "insufficient_evidence"
        assert r_hal.json()["data"]["citations"] == []

    async with _m3_client(
        settings,
        fake_overrides={"chat": FakeProvider(mode="slow", slow_delay_seconds=0.8)},
    ) as (client_slow, _st, _af, _wf, _app):
        tadmin_tok = await _login(client_slow, TADMIN_A_EMAIL)
        analyst2_tok = await _login(client_slow, ANALYST_A1_2_EMAIL)
        analyst2_id = DEMO_USERS[5][0]
        base_p = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        r_kbs = await client_slow.get(f"{base_p}/knowledge-bases", headers=_auth(analyst2_tok))
        seeded_kb = next(
            k["id"]
            for k in r_kbs.json()["data"]["items"]
            if k["name"] == "华东二手车拍卖业务知识库"
        )

        r_members = await client_slow.get(f"{base_p}/members", headers=_auth(tadmin_tok))
        a2_member = next(
            m for m in r_members.json()["data"]["items"] if m["user_id"] == str(analyst2_id)
        )
        a2_rev = a2_member["revision"]

        async def _revoke_midflight() -> None:
            await asyncio.sleep(0.2)
            r_rev = await client_slow.delete(
                f"{base_p}/members/{analyst2_id}",
                headers=_auth(tadmin_tok, **{"If-Match": f'"{a2_rev}"'}),
            )
            assert r_rev.status_code == 204

        sentinel_rev = f"REVOKED_MIDFLIGHT_{uuid4().hex[:6]}"
        try:
            res_qa, _ = await asyncio.gather(
                client_slow.post(
                    f"{base_p}/knowledge-bases/{seeded_kb}/query",
                    headers=_auth(analyst2_tok, **{"Idempotency-Key": uuid4().hex}),
                    json={"question": f"AM-X7 2026款 {sentinel_rev} 料号是什么？"},
                ),
                _revoke_midflight(),
            )
            assert res_qa.status_code in (401, 403, 404)

            # Confirm ZERO DB messages persisted after mid-flight revocation
            migrator = create_engine(settings.migrator_database_url)
            try:
                async with migrator.connect() as conn:
                    cnt = (
                        await conn.execute(
                            text(
                                "SELECT count(*) FROM public.messages "
                                "WHERE owner_user_id = :uid AND content LIKE :pat"
                            ),
                            {"uid": analyst2_id, "pat": f"%{sentinel_rev}%"},
                        )
                    ).scalar_one()
                    assert int(cnt) == 0
            finally:
                await migrator.dispose()
        finally:
            # Restore analyst2 membership for clean shared fixture state
            migrator = create_engine(settings.migrator_database_url)
            try:
                async with migrator.begin() as conn:
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.project_memberships (
                                tenant_id, project_id, user_id, role, status
                            ) VALUES (:tid, :pid, :uid, 'analyst', 'active')
                            ON CONFLICT (tenant_id, project_id, user_id) DO UPDATE
                            SET status = 'active', role = 'analyst'
                            """
                        ),
                        {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "uid": analyst2_id},
                    )
            finally:
                await migrator.dispose()
