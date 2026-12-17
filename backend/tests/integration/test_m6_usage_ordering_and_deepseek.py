"""M6 integration & unit tests: tenant call counter, QA ordering, and DeepSeek gateway."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.access.permissions import PERM_PROJECT_QA_QUERY, PERM_TENANT_AUDIT_READ
from app.access.scope import ProjectScope
from app.access.service import VerifiedContext
from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m1_fixtures,
    _seed_m3_fixtures,
)
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork, create_engine, create_session_factory
from app.core.errors import AppError
from app.core.storage import S3ObjectStorage
from app.main import create_app
from app.model_gateway.adapters import DeepSeekAdapter, register_adapters
from app.model_gateway.gateway import (
    DEEPSEEK_CHAT_PROFILE_ID,
    DEFAULT_CHAT_PROFILE_ID,
    ModelGatewayService,
)
from app.model_gateway.protocols import ChatMessage, GatewayError, ModelCall
from app.qa.prompt_guard import extract_json_object, verify_structured_qa_output
from app.retrieval.hybrid import RetrievedEvidence

OWNER_A_ID = DEMO_USERS[1][0]
ANALYST_A1_1_ID = DEMO_USERS[4][0]
PLATFORM_ADMIN_ID = DEMO_USERS[0][0]


async def test_tenant_usage_summary_counts_calls_without_project_scope() -> None:
    """Verify get_tenant_usage_summary returns non-zero total_calls matching ledger rows."""
    await _seed_m1_fixtures()
    await _seed_m3_fixtures()
    settings = get_settings()
    api_engine = create_engine(settings.database_url)
    migrator_engine = create_engine(settings.migrator_database_url)
    api_factory = create_session_factory(api_engine)
    today_utc = datetime.now(UTC).date()
    synthetic_rec_id = uuid4()

    try:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO public.model_call_records (
                        id, tenant_id, project_id, request_id, call_seq, profile_id,
                        budget_date, call_kind, status, reserved_tokens, reserved_cost_micro,
                        settled_tokens, settled_cost_micro
                    ) VALUES (
                        :id, :tid, :pid, :req_id, 1, :profile_id,
                        :bdate, 'chat', 'settled', 200, 100, 120, 60
                    )
                    """
                ),
                {
                    "id": synthetic_rec_id,
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A1_ID,
                    "req_id": f"m6-usage-{synthetic_rec_id.hex[:8]}",
                    "profile_id": DEFAULT_CHAT_PROFILE_ID,
                    "bdate": today_utc,
                },
            )
            expected_total = int(
                (
                    await conn.execute(
                        text(
                            "SELECT count(*)::integer FROM public.model_call_records "
                            "WHERE tenant_id = :tid AND budget_date = :bdate"
                        ),
                        {"tid": TENANT_A_ID, "bdate": today_utc},
                    )
                ).scalar_one()
            )
            assert expected_total >= 1

        gateway = ModelGatewayService(api_factory, settings=settings)
        ctx = VerifiedContext(
            user_id=OWNER_A_ID,
            session_id=uuid4(),
            email=DEMO_USERS[1][1],
            username=DEMO_USERS[1][2],
            is_platform_admin=False,
            tenant_id=TENANT_A_ID,
            tenant_role="tenant_owner",
            project_id=None,
            project_role=None,
            permissions=frozenset({PERM_TENANT_AUDIT_READ}),
        )
        summary = await gateway.get_tenant_usage_summary(
            ctx=ctx, tenant_id=TENANT_A_ID, budget_date=today_utc
        )
        assert summary.total_calls == expected_total
        assert summary.total_calls >= 1

        # Cross-tenant direct invocation of SECURITY DEFINER helper must fail
        async with ScopedUnitOfWork(
            api_factory, user_id=OWNER_A_ID, tenant_id=TENANT_A_ID
        ) as uow:
            with pytest.raises(DBAPIError, match="tenant scope mismatch"):
                await uow.session.execute(
                    text("SELECT * FROM public.app_tenant_model_call_counts(:tid, :bdate)"),
                    {"tid": TENANT_B_ID, "bdate": today_utc},
                )
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.model_call_records WHERE id = :id"),
                {"id": synthetic_rec_id},
            )
        await api_engine.dispose()
        await migrator_engine.dispose()


async def test_qa_conversation_messages_deterministic_user_before_assistant() -> None:
    """Ensure user prompt always precedes assistant response across multiple QA turns."""
    await _seed_m1_fixtures()
    await _seed_m3_fixtures()
    settings = get_settings()
    app = create_app(settings)
    api_engine = create_engine(settings.database_url)
    migrator_engine = create_engine(settings.migrator_database_url)
    app.state.db_engine = api_engine
    app.state.s3_storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    conv_id: str | None = None

    try:
        async with migrator_engine.connect() as conn:
            kb_id = str(
                (
                    await conn.execute(
                        text(
                            "SELECT id FROM public.knowledge_bases "
                            "WHERE tenant_id = :tid AND project_id = :pid "
                            "ORDER BY created_at ASC LIMIT 1"
                        ),
                        {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID},
                    )
                ).scalar_one()
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            login_resp = await client.post(
                "/api/v1/auth/login",
                json={"email": DEMO_USERS[4][1], "password": DEMO_PASSWORD},
            )
            assert login_resp.status_code == 200
            token = str(login_resp.json()["data"]["access_token"])
            base_url = (
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/knowledge-bases/{kb_id}"
            )

            for idx in range(5):
                q_resp = await client.post(
                    f"{base_url}/query",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Idempotency-Key": f"m6-order-{uuid4().hex}",
                    },
                    json={
                        "conversation_id": conv_id,
                        "question": f"AM-X7 2026款车型参数查询第{idx + 1}轮",
                    },
                )
                assert q_resp.status_code == 200, q_resp.text
                conv_id = str(q_resp.json()["data"]["conversation_id"])

            assert conv_id is not None
            msg_resp = await client.get(
                f"{base_url}/conversations/{conv_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert msg_resp.status_code == 200, msg_resp.text
            items = msg_resp.json()["data"]["items"]
            assert [m["role"] for m in items] == ["user", "assistant"] * 5
    finally:
        if conv_id is not None:
            async with migrator_engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM public.conversations WHERE id = :cid"),
                    {"cid": UUID(conv_id)},
                )
        await api_engine.dispose()
        await migrator_engine.dispose()


async def test_deepseek_adapter_json_mode_credentials_and_citation_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DeepSeek json_object payload, 401 handling, JSON wrapper, and missing key guard."""
    captured_payloads: list[dict[str, object]] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        if request.headers.get("Authorization") == "Bearer bad-key":
            return httpx.Response(status_code=401, json={"error": "unauthorized"})
        return httpx.Response(
            status_code=200,
            json={
                "model": "deepseek-chat",
                "choices": [
                    {
                        "message": {
                            "content": (
                                "Here is JSON:\n```json\n"
                                '{"status": "answered", '
                                '"answer": "保证金为1800元 [E1]", '
                                '"cited_evidence_ids": ["E1"]}\n```'
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 42, "completion_tokens": 18},
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        adapter = DeepSeekAdapter(
            base_url="https://api.deepseek.com/v1",
            api_key="sk-test-valid",
            model_name="deepseek-chat",
            endpoint_class="cloud_public",
            client=client,
        )
        call = ModelCall(
            scope=ProjectScope(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                user_id=ANALYST_A1_1_ID,
                permissions=frozenset({PERM_PROJECT_QA_QUERY}),
            ),
            request_id="ds-test-1",
            call_seq=1,
            profile_id=DEEPSEEK_CHAT_PROFILE_ID,
            timeout_seconds=10.0,
        )

        # Prompt mentioning JSON enables response_format=json_object
        gen = await adapter.generate(
            call,
            [ChatMessage(role="user", content="Return strict JSON")],
            max_output_tokens=200,
        )
        assert captured_payloads[-1]["response_format"] == {"type": "json_object"}
        assert captured_payloads[-1]["model"] == "deepseek-flash"
        assert captured_payloads[-1]["thinking"] == {"type": "disabled"}
        assert gen.input_tokens == 42
        assert gen.output_tokens == 18

        # Prompt without JSON omits response_format
        await adapter.generate(
            call,
            [ChatMessage(role="user", content="Ping hello")],
            max_output_tokens=50,
        )
        assert "response_format" not in captured_payloads[-1]

        bad_adapter = DeepSeekAdapter(
            base_url="https://api.deepseek.com/v1",
            api_key="bad-key",
            model_name="deepseek-chat",
            endpoint_class="cloud_public",
            client=client,
        )
        with pytest.raises(GatewayError) as exc_auth:
            await bad_adapter.generate(
                call,
                [ChatMessage(role="user", content="Ping")],
                max_output_tokens=50,
            )
        assert exc_auth.value.code == "INVALID_PROVIDER_CREDENTIALS"

    # extract_json_object + citation whitelist rejection of hallucinated IDs
    ev = RetrievedEvidence(
        citation_label="E1",
        document_id=uuid4(),
        version_id=uuid4(),
        chunk_id=uuid4(),
        version_no=1,
        display_name="拍卖交割手册",
        category="operations",
        tags=("auction",),
        effective_from=None,
        effective_to=None,
        section_path="第一章",
        page_start=1,
        page_end=1,
        content="拍卖交割保证金为1800元。",
        rrf_score=0.95,
        lexical_rank=1,
        vector_rank=1,
    )
    assert extract_json_object('Result: {"ok": true} trailing') == {"ok": True}
    status_ok, ans_ok, cites_ok = verify_structured_qa_output(raw_text=gen.text, evidences=[ev])
    assert status_ok == "active"
    assert "1800元" in ans_ok
    assert len(cites_ok) == 1

    status_bad, _, cites_bad = verify_structured_qa_output(
        raw_text='{"status":"answered","answer":"fake","cited_evidence_ids":["E999"]}',
        evidences=[ev],
    )
    assert status_bad == "insufficient_evidence"
    assert cites_bad == []

    # Missing DEEPSEEK_API_KEY fails cleanly on probe and runtime calls
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    await _seed_m1_fixtures()
    await _seed_m3_fixtures()
    register_adapters()
    settings = get_settings().model_copy(update={"deepseek_api_key": ""})
    api_engine = create_engine(settings.database_url)
    api_factory = create_session_factory(api_engine)
    try:
        gateway = ModelGatewayService(api_factory, settings=settings)
        admin_ctx = VerifiedContext(
            user_id=PLATFORM_ADMIN_ID,
            session_id=uuid4(),
            email=DEMO_USERS[0][1],
            username=DEMO_USERS[0][2],
            is_platform_admin=True,
            tenant_id=None,
            tenant_role=None,
            project_id=None,
            project_role=None,
            permissions=frozenset({"platform:probe"}),
        )
        probe_res = await gateway.test_model_profile(
            ctx=admin_ctx, profile_id=DEEPSEEK_CHAT_PROFILE_ID
        )
        assert probe_res.ok is False
        assert probe_res.detail.startswith("MISSING_CREDENTIAL:")

        scope = ProjectScope(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            user_id=ANALYST_A1_1_ID,
            permissions=frozenset({PERM_PROJECT_QA_QUERY}),
        )
        with pytest.raises(AppError) as exc_missing:
            await gateway.generate_chat(
                scope=scope,
                profile_id=DEEPSEEK_CHAT_PROFILE_ID,
                request_id=f"ds-missing-{uuid4().hex[:8]}",
                call_seq=1,
                messages=[ChatMessage(role="user", content="hello")],
                max_output_tokens=32,
            )
        assert exc_missing.value.status_code == 503
        assert exc_missing.value.code == "MISSING_CREDENTIAL"
    finally:
        await api_engine.dispose()
