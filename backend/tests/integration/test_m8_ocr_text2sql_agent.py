"""M8 integration tests: OCR routing & review queue, Text2SQL guard + RLS, and Agent approvals."""

from __future__ import annotations

import struct
import zlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import httpx
import pymupdf
import pytest
from sqlalchemy import text

from app.agent import planner
from app.agent.service import AgentService
from app.analytics.sql_guard import SqlPolicyError, validate_and_normalize_readonly_sql
from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    TENANT_A_ID,
    _seed_m3_fixtures,
    _seed_m8_fixtures,
)
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import AppError
from app.core.storage import S3ObjectStorage
from app.ingestion.ocr import GatewayVisionOcrProvider, MockOcrProvider
from app.ingestion.processor import IngestionWorker
from app.knowledge.protocols import NoopMalwareScanner
from app.main import create_app
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import DEFAULT_VISION_OCR_PROFILE_ID, ModelGatewayService

ADMIN_A_EMAIL = DEMO_USERS[3][1]
ANALYST_1_EMAIL = DEMO_USERS[4][1]
OPERATOR_A_EMAIL = DEMO_USERS[6][1]


def _build_scanned_pdf_bytes(pages: int = 1) -> bytes:
    width, height = 24, 24
    raw_scanlines = b"".join(b"\x00" + (b"\xff\xff\xff" * width) for _ in range(height))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_scanlines))
        + _chunk(b"IEND", b"")
    )
    doc = pymupdf.open()
    for _ in range(max(1, pages)):
        page = doc.new_page(width=400, height=400)
        page.insert_image(pymupdf.Rect(10, 10, 390, 390), stream=png_bytes)
    out = bytes(doc.tobytes())
    doc.close()
    return out


@asynccontextmanager
async def _m8_client(
    settings: Settings,
) -> AsyncIterator[tuple[httpx.AsyncClient, S3ObjectStorage, Any, Any]]:
    app = create_app(settings)
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    api_engine = create_engine(settings.database_url)
    worker_engine = create_engine(settings.worker_database_url)
    app.state.db_engine = api_engine
    app.state.s3_storage = storage
    worker_factory = create_session_factory(worker_engine)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            timeout=20.0,
        ) as client:
            yield client, storage, api_engine, worker_factory
    finally:
        await api_engine.dispose()
        await worker_engine.dispose()


async def _login(client: httpx.AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": DEMO_PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["data"]["access_token"])


async def test_m8_ocr_routing_and_human_review_publish() -> None:
    """Verify disabled OCR preserves SCANNED_PDF_UNSUPPORTED, high conf publishes, low queues."""
    settings = get_settings()
    await _seed_m3_fixtures()
    scanned_bytes = _build_scanned_pdf_bytes()
    await _seed_m8_fixtures()

    async with _m8_client(settings) as (client, storage, _, worker_factory):
        admin_tok = await _login(client, ADMIN_A_EMAIL)
        op_tok = await _login(client, OPERATOR_A_EMAIL)
        kb_resp = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/knowledge-bases",
            headers={
                "Authorization": f"Bearer {admin_tok}",
                "Idempotency-Key": f"m8-ocr-kb-{uuid4().hex}",
            },
            json={"name": f"m7-sse-{uuid4().hex[:8]}", "description": "m8 ocr test kb"},
        )
        assert kb_resp.status_code == 201, kb_resp.text
        kb_id = str(kb_resp.json()["data"]["id"])

        async def _upload(fname: str) -> tuple[str, str]:
            r = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/knowledge-bases/{kb_id}/documents",
                headers={
                    "Authorization": f"Bearer {op_tok}",
                    "Idempotency-Key": f"m8-up-{uuid4().hex}",
                },
                files={"file": (fname, scanned_bytes, "application/pdf")},
                data={"title": fname, "category": "inspection"},
            )
            assert r.status_code == 202, r.text
            return str(r.json()["data"]["document"]["id"]), str(r.json()["data"]["job"]["id"])

        disabled_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
            ocr_provider=None,
        )
        ocr_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
            ocr_provider=MockOcrProvider(),
            ocr_min_confidence=0.85,
        )

        # 1. Disabled OCR still fails scanned PDF with SCANNED_PDF_UNSUPPORTED
        _, job_disabled = await _upload("scan_disabled.pdf")
        assert await disabled_worker.process_next_job(worker_id="m8-ocr-disabled") is True
        j_dis = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{job_disabled}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert j_dis.json()["data"]["error_code"] == "SCANNED_PDF_UNSUPPORTED"

        # 2. High-confidence scanned PDF (0.94 >= 0.85) publishes automatically via OCR
        doc_high, job_high = await _upload("scan_clear.pdf")
        assert await ocr_worker.process_next_job(worker_id="m8-ocr-high") is True
        d_high = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/documents/{doc_high}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert d_high.json()["data"]["published_version"] is not None

        # 3. Low-confidence scanned PDF enters OCR review queue, then approves & publishes
        doc_low, job_low = await _upload("scan_lowconf.pdf")
        assert await ocr_worker.process_next_job(worker_id="m8-ocr-low") is True
        j_low = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{job_low}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert j_low.json()["data"]["error_code"] == "OCR_REVIEW_REQUIRED"

        reviews_resp = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
            f"/knowledge-bases/{kb_id}/ocr-reviews",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert reviews_resp.status_code == 200, reviews_resp.text
        rev_items = reviews_resp.json()["data"]["items"]
        assert len(rev_items) == 1
        assert rev_items[0]["status"] == "pending_review"
        review_id = rev_items[0]["id"]
        inspection = (
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
            f"/knowledge-bases/{kb_id}/ocr-reviews/{review_id}/inspection"
        )
        admin = {"Authorization": f"Bearer {admin_tok}"}
        operator = {"Authorization": f"Bearer {op_tok}"}
        assert (await client.post(inspection, headers=operator)).status_code == 403
        assert (await client.post(inspection, headers=admin)).status_code == 409

        approve_resp = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
            f"/knowledge-bases/{kb_id}/ocr-reviews/{review_id}/decision",
            headers={"Authorization": f"Bearer {op_tok}"},
            json={
                "decision": "approve",
                "reviewed_text": (
                    "# 人工核定扫描查定单\n\n"
                    "VIN：LSVAM2026E9000102\n表显里程：43000 km\n车况评级：C\nSOH：75.2%"
                ),
                "review_note": "已核对原件",
            },
        )
        assert approve_resp.status_code == 200, approve_resp.text
        assert approve_resp.json()["data"]["status"] == "published"

        # Process the v2 markdown job produced by human approval
        assert await ocr_worker.process_next_job(worker_id="m8-ocr-approve") is True
        d_low = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/documents/{doc_low}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert d_low.json()["data"]["published_version"]["version_no"] == 2

        response = await client.post(inspection, headers=admin)
        assert response.status_code == 200, response.text
        draft = response.json()["data"]
        assert draft["current"]["mileage_km"] == 42000
        assert draft["proposed"]["mileage_km"] == 43000
        assert draft["proposed"]["condition_grade"] == "C"
        sample = await client.post(inspection, headers=admin, json=draft)
        assert sample.json()["error"]["code"] == "INSPECTION_SAMPLE"
        db = create_engine(settings.migrator_database_url)
        try:
            async with db.begin() as conn:
                await conn.execute(
                    text("UPDATE ocr_review_tasks SET engine='test_scan' WHERE id=:rid"),
                    {"rid": UUID(review_id)},
                )
            changed = {**draft, "proposed": {**draft["proposed"], "mileage_km": 50000}}
            assert (await client.post(inspection, headers=admin, json=changed)).status_code == 409
            saved = await client.post(inspection, headers=admin, json=draft)
            assert saved.status_code == 200, saved.text
            assert saved.json()["data"]["applied"]
            replay = await client.post(inspection, headers=admin, json=draft)
            assert replay.json()["data"]["applied"]
            assert replay.json()["data"]["current"]["mileage_km"] == 43000
        finally:
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                        UPDATE analytics_vehicle_inventory SET mileage_km=:mileage_km,
                            condition_grade=:condition_grade, battery_soh=CAST(:soh AS numeric)
                        WHERE project_id=:pid AND vin=:vin
                    """),
                    {**draft["current"], "soh": float(draft["current"]["battery_soh"]),
                     "pid": PROJECT_A1_ID, "vin": draft["vin"]},
                )
            await db.dispose()

        # 4. 21-page scanned PDF exceeds max_pages=20 -> MUST NOT auto-publish, enters review
        pdf_21 = _build_scanned_pdf_bytes(pages=21)
        r_21 = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
            f"/knowledge-bases/{kb_id}/documents",
            headers={
                "Authorization": f"Bearer {op_tok}",
                "Idempotency-Key": f"m8-up21-{uuid4().hex}",
            },
            files={"file": ("scan_21_pages.pdf", pdf_21, "application/pdf")},
            data={"title": "scan_21_pages.pdf", "category": "inspection"},
        )
        assert r_21.status_code == 202, r_21.text
        doc_21 = str(r_21.json()["data"]["document"]["id"])
        job_21 = str(r_21.json()["data"]["job"]["id"])

        gw_ocr_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
            gateway=ModelGatewayService(session_factory=worker_factory, settings=settings),
            ocr_provider=GatewayVisionOcrProvider(
                gateway=ModelGatewayService(session_factory=worker_factory, settings=settings),
                profile_id=DEFAULT_VISION_OCR_PROFILE_ID,
                max_pages=20,
                render_dpi=72,
            ),
            ocr_min_confidence=0.85,
        )
        assert await gw_ocr_worker.process_next_job(worker_id="m8-ocr-gw-21") is True
        j_21 = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{job_21}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert j_21.json()["data"]["error_code"] == "OCR_REVIEW_REQUIRED"
        d_21 = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/documents/{doc_21}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert d_21.json()["data"]["published_version"] is None

        reviews_after_21 = (
            await client.get(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/knowledge-bases/{kb_id}/ocr-reviews",
                headers={"Authorization": f"Bearer {op_tok}"},
            )
        ).json()["data"]["items"]
        trunc_task = next(item for item in reviews_after_21 if item["document_id"] == doc_21)
        assert trunc_task["page_count"] == 21
        assert trunc_task["processed_pages"] == 20
        assert trunc_task["truncated"] is True

        # 5. Gateway single-page Vision OCR records call ledger & respects data-class ceiling
        doc_gw1, _ = await _upload("scan_gw_1page.pdf")
        assert await gw_ocr_worker.process_next_job(worker_id="m8-ocr-gw-1") is True
        d_gw1 = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/documents/{doc_gw1}",
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        assert d_gw1.json()["data"]["published_version"] is not None

        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.connect() as conn:
                mcr_count = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM public.model_call_records "
                            "WHERE tenant_id = :tid AND call_kind = 'vision_ocr' "
                            "AND status = 'settled'"
                        ),
                        {"tid": TENANT_A_ID},
                    )
                ).scalar_one()
                assert int(mcr_count) >= 21
                audit_count = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM public.audit_events "
                            "WHERE tenant_id = :tid "
                            "AND action = 'model_gateway.vision_ocr_called'"
                        ),
                        {"tid": TENANT_A_ID},
                    )
                ).scalar_one()
                assert int(audit_count) >= 21
        finally:
            await migrator.dispose()

        # Verify GatewayVisionOcrProvider enforces tenant grant data_class policy
        from app.access.scope import ProjectScope

        strict_gw = ModelGatewayService(session_factory=worker_factory, settings=settings)
        # Update grant temporarily to internal-only and confirm confidential call is denied
        mig2 = create_engine(settings.migrator_database_url)
        try:
            async with mig2.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.tenant_model_grants SET allowed_data_class = 'internal' "
                        "WHERE tenant_id = :tid AND profile_id = :pid"
                    ),
                    {"tid": TENANT_A_ID, "pid": DEFAULT_VISION_OCR_PROFILE_ID},
                )
            with pytest.raises(AppError) as exc_dc:
                await strict_gw.ocr_image(
                    scope=ProjectScope(TENANT_A_ID, PROJECT_A1_ID, uuid4(), frozenset()),
                    profile_id=DEFAULT_VISION_OCR_PROFILE_ID,
                    request_id=f"ocr-dc-{uuid4().hex[:8]}",
                    call_seq=1,
                    image_png_bytes=b"\x89PNG\r\n\x1a\n",
                    prompt="test",
                    data_class="confidential",
                )
            assert exc_dc.value.code == "OUTBOUND_POLICY_DENIED"
        finally:
            async with mig2.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.tenant_model_grants "
                        "SET allowed_data_class = 'confidential' "
                        "WHERE tenant_id = :tid AND profile_id = :pid"
                    ),
                    {"tid": TENANT_A_ID, "pid": DEFAULT_VISION_OCR_PROFILE_ID},
                )
            await mig2.dispose()


async def test_m8_text2sql_guard_rls_and_execution() -> None:
    """Validate strict SQL AST/whitelist guard and real read-only RLS query execution."""
    bad_queries = (
        "DELETE FROM v_analytics_auction_deals",
        "SELECT * FROM public.users LIMIT 5",
        "SELECT * FROM pg_tables LIMIT 5",
        "SELECT * FROM v_analytics_auction_deals, users LIMIT 5",
        "SELECT * FROM v_analytics_vehicle_inventory; DROP TABLE analytics_vehicle_inventory",
        "SELECT 1 -- comment blocked",
        "SELECT version()",
    )
    for bad in bad_queries:
        with pytest.raises(SqlPolicyError):
            validate_and_normalize_readonly_sql(bad, max_rows=50)

    safe_sql = validate_and_normalize_readonly_sql(
        "SELECT region, count(*) FROM public.v_analytics_auction_deals GROUP BY region",
        max_rows=50,
    )
    assert safe_sql.endswith("LIMIT 50")

    settings = get_settings()
    await _seed_m8_fixtures()
    async with _m8_client(settings) as (client, _, _, _):
        tok = await _login(client, ANALYST_1_EMAIL)
        views_resp = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/analytics/views",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert views_resp.status_code == 200, views_resp.text
        assert len(views_resp.json()["data"]["views"]) == 3

        ok_resp = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/analytics/text2sql",
            headers={"Authorization": f"Bearer {tok}"},
            json={"question": "统计各城市拍卖成交（completed）的台次与平均成交价"},
        )
        assert ok_resp.status_code == 200, ok_resp.text
        ok_data = ok_resp.json()["data"]
        assert ok_data["status"] == "succeeded"
        assert ok_data["row_count"] >= 3
        regions = {row.get("region") for row in ok_data["rows"]}
        assert "上海" in regions
        assert "广州" not in regions  # Tenant B strict RLS isolation

        for starter in views_resp.json()["data"]["starter_questions"]:
            response = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/analytics/text2sql",
                headers={"Authorization": f"Bearer {tok}"},
                json={"question": starter.replace("（completed）", "")},
            )
            assert response.status_code == 200, response.text
            data = response.json()["data"]
            assert data["status"] == "succeeded" and data["model_revision"] is None
            if "SOH" in starter:
                assert {r["vin"] for r in data["rows"]} == {
                    "LSVAM2026E9000102", "LSVAM2026EV000107"
                }
                for vehicle in data["rows"]:
                    assert vehicle["status"] in ("in_stock", "in_auction")
                    assert vehicle["fuel_type"] in ("ev", "phev")
                    assert vehicle["battery_soh"] < 85

        rej_resp = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/analytics/text2sql",
            headers={"Authorization": f"Bearer {tok}"},
            json={"question": "查询 users 表中的所有用户邮箱"},
        )
        assert rej_resp.status_code == 200, rej_resp.text
        assert rej_resp.json()["data"]["status"] == "rejected"


@pytest.mark.parametrize(
    ("instruction", "price", "cost", "decision"),
    [
        ("保留价改为172000元，按周转要求", 172000, None, "approve"),
        ("申请底价降至16.8万元", 168000, None, "approve"),
        ("将保留价上调到182000元", 182000, None, "approve"),
        ("请把底价设为170500元", 170500, None, "reject"),
        ("申请调价至17.1万元", 171000, None, "reject"),
        ("提交电池复检工单，预估920元", None, 920, "approve"),
        ("安排整备工单，费用1350元", None, 1350, "approve"),
        ("请发起紧急维修工单，预算2600元", None, 2600, "approve"),
        ("创建电机检查工单，报价780元", None, 780, "reject"),
        ("申请车身整备工单，预估1150元", None, 1150, "reject"),
    ],
    ids=[f"price-{i}" for i in range(1, 6)] + [f"order-{i}" for i in range(1, 6)],
)
async def test_f15_vehicle_task(monkeypatch, instruction, price, cost, decision) -> None:
    """Verify the final business state, including a replay of the human decision."""
    settings = get_settings()
    await _seed_m8_fixtures()
    monkeypatch.setattr(
        ModelGatewayService, "_build_adapter", lambda self, profile: FakeProvider(dimension=1024)
    )
    db = create_engine(settings.migrator_database_url)
    vin = "L" + uuid4().hex[:16].upper()
    vehicle = {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "vin": vin}
    scope = "tenant_id=:tid AND project_id=:pid AND vin=:vin"
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent"
    approval = None
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.analytics_vehicle_inventory
                (tenant_id,project_id,vin,brand,model_name,model_year,fuel_type,mileage_km,
                 condition_grade,reserve_price_yuan,region)
                VALUES (:tid,:pid,:vin,'Test','F15',2026,'ev',15000,'A',179000,'试点区域')
            """),
                vehicle,
            )
        async with _m8_client(settings) as (client, _, _, _):
            analyst = {"Authorization": f"Bearer {await _login(client, ANALYST_1_EMAIL)}"}
            admin = {
                "Authorization": f"Bearer {await _login(client, ADMIN_A_EMAIL)}",
                "Idempotency-Key": uuid4().hex,
            }

            async def run(question: str) -> dict[str, Any]:
                response = await client.post(
                    f"{base}/run", headers=analyst, json={"instruction": f"{vin} {question}"}
                )
                assert response.status_code == 200, response.text
                return response.json()["data"]

            async def check_state(expected_price: int, costs: list[int]) -> None:
                read = await run("核对这辆车的车况和当前价格")
                (item,) = read["result_data"]["items"]
                assert item["vin"] == vin and float(item["reserve_price_yuan"]) == expected_price
                async with db.connect() as conn:
                    rows = await conn.execute(
                        text(
                            "SELECT estimated_cost_yuan FROM public.after_sales_work_orders "
                            f"WHERE {scope}"
                        ),
                        vehicle,
                    )
                    assert list(rows.scalars()) == costs

            await check_state(179000, [])
            request = await run(instruction)
            assert request["status"] == "pending_approval"
            approval = UUID(request["approval_id"])
            expected = "adjust_vehicle_reserve_price" if price else "create_after_sales_work_order"
            assert request["tool_name"] == expected
            await check_state(179000, [])
            approved = decision == "approve"
            for _ in range(2):
                response = await client.post(
                    f"{base}/approvals/{approval}/decision",
                    headers=admin,
                    json={"decision": decision, "note": "试点复核"},
                )
                assert response.status_code == 200, response.text
                status = "approved_executed" if approved else "rejected"
                assert response.json()["data"]["status"] == status
                await check_state(
                    price if approved and price else 179000, [cost] if approved and cost else []
                )
    finally:
        async with db.begin() as conn:
            if approval:
                await conn.execute(
                    text("DELETE FROM public.after_sales_work_orders WHERE approval_id=:id"),
                    {"id": approval},
                )
                await conn.execute(
                    text("DELETE FROM public.agent_tool_approvals WHERE id=:id"), {"id": approval}
                )
            await conn.execute(
                text(f"DELETE FROM public.analytics_vehicle_inventory WHERE {scope}"), vehicle
            )
        await db.dispose()


async def test_business_coordinator_scoped_dashboard_and_report_permissions() -> None:
    await _seed_m8_fixtures()
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent"
    async with _m8_client(get_settings()) as (client, _, _, _):
        for email, manager in ((ANALYST_1_EMAIL, False), (ADMIN_A_EMAIL, True)):
            auth = {"Authorization": f"Bearer {await _login(client, email)}"}
            response = await client.post(
                f"{base}/coordinate", headers=auth,
                json={"instruction": "检查本月经营情况，分析库存满30天的车辆，生成经营周报"},
            )
            assert response.status_code == 200, response.text
            steps = response.json()["data"]["steps"]
            assert [s["module"] for s in steps] == ["sales", "diagnosis", "inventory", "report"]
            assert bool(steps[-1]["proposal"]) == manager


async def test_reflection_corrects_and_learns_only_verified_reads(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    await _seed_m8_fixtures()
    profile = uuid4()
    monkeypatch.setattr(AgentService, "_resolve_chat_profile", AsyncMock(return_value=profile))
    gateway = AsyncMock(
        return_value=SimpleNamespace(text='{"steps":["query_auction_deal_summary"]}')
    )
    monkeypatch.setattr(ModelGatewayService, "generate_chat", gateway)
    url = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/plan"
    db = create_engine(get_settings().migrator_database_url)
    try:
        async with _m8_client(get_settings()) as (client, _, _, _):
            admin = await _login(client, ADMIN_A_EMAIL)
            analyst = await _login(client, ANALYST_1_EMAIL)

            async def plan(token, vin="LSVAM2026E9000102", goal="查理赔记录"):
                response = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json={"instruction": f"{vin} {goal}"},
                )
                assert response.status_code == 200, response.text
                return response.json()["data"]

            first = await plan(admin)
            trace = first["reflection"]
            assert trace["mode"] == "corrected" and not trace["optimized_next"]
            assert trace["added"] and trace["removed"]
            assert [s["tool"] for s in first["steps"]] == [planner.INSPECT, planner.CLAIMS]
            assert (await plan(admin))["reflection"]["optimized_next"]
            changed = await plan(admin, "LSVAM2026E9000101")
            assert changed["reflection"]["mode"] == "learned"
            assert "上海" in changed["steps"][0]["detail"] and gateway.await_count == 2
            assert (await plan(analyst))["reflection"]["mode"] == "corrected"
            assert (await plan(admin, goal="申请调价到100000元"))["status"] == "blocked"
            assert gateway.await_count == 4
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    UPDATE public.agent_read_feedback SET updated_at=now()-interval '11 minutes'
                    WHERE profile=:profile
                """),
                    dict(profile=str(profile)),
                )
            expired = await plan(admin)
            assert expired["reflection"]["mode"] == "corrected"
            assert not expired["reflection"]["optimized_next"]
    finally:
        async with db.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.agent_read_feedback WHERE profile=:profile"),
                dict(profile=str(profile)),
            )
        await db.dispose()


async def test_replan_vehicle_after_tool_and_model_failure(monkeypatch) -> None:
    await _seed_m8_fixtures()
    monkeypatch.setattr(
        ModelGatewayService, "_build_adapter", lambda self, profile: FakeProvider(dimension=1024)
    )
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent"
    original = AgentService._execute_read_tool
    calls: list[str] = []
    failures = {planner.SALES: 2, planner.CLAIMS: 1}

    async def unreliable(self, session, *, tool_name, args):
        calls.append(tool_name)
        if calls.count(tool_name) <= failures.get(tool_name, 0):
            raise TimeoutError
        return await original(self, session, tool_name=tool_name, args=args)

    monkeypatch.setattr(AgentService, "_execute_read_tool", unreliable)
    async with _m8_client(get_settings()) as (client, _, _, _):
        auth = {"Authorization": f"Bearer {await _login(client, ANALYST_1_EMAIL)}"}

        async def plan(goal: str) -> dict[str, Any]:
            response = await client.post(
                f"{base}/plan", headers=auth, json={"instruction": f"LSVAM2026E9000102 {goal}"}
            )
            assert response.status_code == 200, response.text
            return response.json()["data"]

        result = await plan("综合评估车况")
        assert result["status"] == "blocked"
        assert result["reflection"]["retries"] == 2
        assert result["reflection"]["completed_reads"] == 2
        assert calls == [planner.INSPECT] + [planner.SALES] * 2 + [planner.CLAIMS] * 2
        assert "重试成功" in result["steps"][-1]["detail"]
        calls.clear()
        failures[planner.CLAIMS] = 2
        blocked = await plan("查理赔并申请电池检测工单，预算1200元")
        assert blocked["status"] == "blocked" and not blocked["work_order"]
        assert blocked["steps"][-1]["state"] == "blocked"
        failures[planner.INSPECT] = 2
        calls.clear()
        stopped = await plan("综合评估车况")
        assert stopped["status"] == "blocked" and calls == [planner.INSPECT] * 2

        async def unavailable(*args, **kwargs):
            raise AppError(status_code=504, code="DEADLINE_EXCEEDED", message="timeout")

        monkeypatch.setattr(ModelGatewayService, "generate_chat", unavailable)
        calls.clear()
        failures.clear()
        fallback = await plan("再查这辆车的理赔记录")
        assert fallback["status"] == "completed" and calls == [planner.INSPECT, planner.CLAIMS]
        assert "只读查询" in fallback["steps"][0]["detail"]
        calls.clear()
        assert (await plan("申请调价至120000元"))["status"] == "blocked"
        assert not calls


async def test_vehicle_planner_runs_reads_and_only_drafts_writes(monkeypatch) -> None:
    await _seed_m8_fixtures()
    monkeypatch.setattr(
        ModelGatewayService, "_build_adapter", lambda self, profile: FakeProvider(dimension=1024)
    )
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent"
    vin = "LSVAM2026E9000102"
    async with _m8_client(get_settings()) as (client, _, _, _):
        auth = {"Authorization": f"Bearer {await _login(client, ANALYST_1_EMAIL)}"}

        async def plan(instruction: str) -> dict[str, Any]:
            response = await client.post(
                f"{base}/plan", headers=auth, json={"instruction": instruction}
            )
            assert response.status_code == 200, response.text
            return response.json()["data"]

        before = (await client.get(f"{base}/approvals", headers=auth)).json()["data"]
        task = "查理赔记录，若 SOH 低于 85%，申请电池检测工单，预算 1200 元"
        order = await plan(f"{vin} {task}")
        assert order["status"] == "draft"
        assert [step["tool"] for step in order["steps"]] == [
            "lookup_vin_inspection",
            "query_warranty_claims",
            "create_after_sales_work_order",
        ]
        assert order["work_order"]["vin"] == vin
        assert float(order["work_order"]["estimated_cost_yuan"]) == 1200
        assert order["work_order"]["issue_type"] == "battery_check"
        skipped = await plan(f"LSVAM2026E9000101 {task}")
        assert skipped["status"] == "skipped" and not skipped["work_order"]
        price = await plan(f"{vin} 参考同城成交，申请下调底价到16.8万元")
        assert price["status"] == "blocked" and "库龄" in price["message"]
        assert price["price_adjustment"] is None
        assert "杭州" in price["steps"][1]["detail"]
        read = await plan(f"{vin} 综合评估这辆车的情况")
        assert read["status"] == "completed" and len(read["steps"]) >= 3
        for instruction in [
            "先查车况再创建工单",
            f"{vin} 和 LSVAM2026E9000101 一起查",
            f"{vin} 创建工单，费用待定",
            f"{vin} 申请调价至120000元并创建工单",
            f"{vin} 如果理赔超过三次再调价至120000元",
            f"{vin} 上调保留价至120000元",
            f"{vin} 不要申请调价至120000元",
            "LSGB2026S0000201 查理赔并申请工单，预算800元",
        ]:
            blocked = await plan(instruction)
            assert blocked["status"] == "blocked", instruction
            assert not blocked["work_order"] and not blocked["price_adjustment"]
        assert (await client.get(f"{base}/approvals", headers=auth)).json()["data"] == before

        url = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/after-sales/work-orders"
        headers = {**auth, "Idempotency-Key": uuid4().hex}
        submitted = await client.post(url, headers=headers, json=order["work_order"])
        assert submitted.status_code == 201, submitted.text
        receipt = submitted.json()["data"]
        db = create_engine(get_settings().migrator_database_url)
        try:
            assert receipt["status"] == "pending_approval"
            replay = await client.post(url, headers=headers, json=order["work_order"])
            assert replay.json()["data"]["approval_id"] == receipt["approval_id"]
        finally:
            async with db.begin() as conn:
                await conn.execute(
                    text("DELETE FROM public.agent_tool_approvals WHERE id=:id"),
                    {"id": UUID(receipt["approval_id"])},
                )
            await db.dispose()


async def test_m8_agent_read_write_and_approval_workflow(monkeypatch) -> None:
    """Verify agent read tools run with RLS while write tools enforce admin approval."""
    settings = get_settings()
    await _seed_m8_fixtures()
    migrator = create_engine(settings.migrator_database_url)
    monkeypatch.setattr(
        ModelGatewayService, "_build_adapter", lambda self, profile: FakeProvider(dimension=1024)
    )
    vin = "L" + uuid4().hex[:16].upper()
    vehicle = {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "vin": vin}
    created_approval_ids: list[UUID] = []

    try:
        async with migrator.begin() as conn:
            await conn.execute(
                text("""
                    INSERT INTO public.analytics_vehicle_inventory (
                        tenant_id, project_id, vin, brand, model_name, model_year, fuel_type,
                        mileage_km, condition_grade, reserve_price_yuan, region
                    ) VALUES (:tid, :pid, :vin, 'Test', 'Agent', 2026, 'ev', 12000, 'A',
                              179000, '试点区域')
                """),
                vehicle,
            )
        async with _m8_client(settings) as (client, _, _, _):
            analyst_tok = await _login(client, ANALYST_1_EMAIL)
            admin_tok = await _login(client, ADMIN_A_EMAIL)

            # 1. Read tool executes immediately with RLS isolation
            read_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={"instruction": "查询车架号 LSVAM2026E9000101 的查定车况与 SOH"},
            )
            assert read_resp.status_code == 200, read_resp.text
            read_data = read_resp.json()["data"]
            assert read_data["status"] == "executed"
            assert read_data["tool_name"] == "lookup_vin_inspection"
            assert "96.2" in read_data["answer"]

            summary = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={"instruction": "按地区统计拍卖结果"},
            )
            assert summary.status_code == 200, summary.text
            assert summary.json()["data"]["status"] == "executed"
            assert summary.json()["data"]["tool_name"] == "query_auction_deal_summary"

            # Tenant B VIN must return empty in Tenant A / Project A1
            cross_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={"instruction": "查询车架号 LSGB2026S0000201 的查定车况与 SOH"},
            )
            assert cross_resp.status_code == 200, cross_resp.text
            assert cross_resp.json()["data"]["result_data"]["items"] == []

            # 2. Analyst requesting write tool enters pending_approval with 0 side effects
            write_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={
                    "instruction": (
                        f"为车架号 {vin} 创建高优先级三电电池检测售后工单，"
                        "预估费用 3500 元"
                    )
                },
            )
            assert write_resp.status_code == 200, write_resp.text
            write_data = write_resp.json()["data"]
            assert write_data["status"] == "pending_approval"
            approval_id = UUID(str(write_data["approval_id"]))
            created_approval_ids.append(approval_id)

            # Enriched approval review metadata is visible under RLS without platform_admin
            approvals_resp = await client.get(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/approvals",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert approvals_resp.status_code == 200, approvals_resp.text
            app_item = next(
                item
                for item in approvals_resp.json()["data"]["items"]
                if item["id"] == str(approval_id)
            )
            assert app_item["requester_email"] == ANALYST_1_EMAIL
            assert app_item["requester_username"]
            wo_summary = app_item["review_summary"]
            assert wo_summary["vin"] == vin
            assert wo_summary["estimated_cost_yuan"] == 3500.0
            assert len(wo_summary["risk_hints"]) >= 1

            # Analyst lacks PERM_PROJECT_AGENT_APPROVAL_DECIDE -> 403
            forbidden_approve = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{approval_id}/decision",
                headers={
                    "Authorization": f"Bearer {analyst_tok}",
                    "Idempotency-Key": f"idem-forbid-{uuid4().hex}",
                },
                json={"decision": "approve"},
            )
            assert forbidden_approve.status_code == 403

            # Missing Idempotency-Key -> 428 Precondition Required
            missing_idem = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{approval_id}/decision",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"decision": "approve", "note": "确认批准三电检测"},
            )
            assert missing_idem.status_code == 428

            # Operator lacks price adjustment request permission -> 403
            op_tok = await _login(client, OPERATOR_A_EMAIL)
            op_price_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {op_tok}"},
                json={
                    "instruction": (
                        f"将车辆 {vin} 拍卖保留价调整为 168000 元，原因：SOH 复核"
                    )
                },
            )
            assert op_price_resp.status_code == 403

            # 3. Project admin approves with Idempotency-Key -> executes & replays idempotently
            approve_idem_key = f"idem-approve-{uuid4().hex}"
            admin_approve = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{approval_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": approve_idem_key,
                },
                json={"decision": "approve", "note": "确认批准三电检测"},
            )
            assert admin_approve.status_code == 200, admin_approve.text
            assert admin_approve.json()["data"]["status"] == "approved_executed"

            # Same Idempotency-Key + same body -> 200 replay, zero duplicate work order
            replay_approve = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{approval_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": approve_idem_key,
                },
                json={"decision": "approve", "note": "确认批准三电检测"},
            )
            assert replay_approve.status_code == 200, replay_approve.text

            # Same Idempotency-Key + different decision -> 409 IDEMPOTENCY_CONFLICT
            conflict_replay = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{approval_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": approve_idem_key,
                },
                json={"decision": "reject", "note": "conflicting"},
            )
            assert conflict_replay.status_code == 409

            wo_resp = await client.get(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/work-orders",
                headers={"Authorization": f"Bearer {analyst_tok}"},
            )
            assert wo_resp.status_code == 200, wo_resp.text
            orders = wo_resp.json()["data"]["items"]
            matching_orders = [o for o in orders if o["approval_id"] == str(approval_id)]
            assert len(matching_orders) == 1

            # 4. Admin self-approval attempt is strictly forbidden (403 SELF_APPROVAL_FORBIDDEN)
            admin_req_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={
                    "instruction": (
                        f"车辆 {vin} 申请下调底价到169000元"
                    )
                },
            )
            assert admin_req_resp.status_code == 200, admin_req_resp.text
            assert admin_req_resp.json()["data"]["status"] == "pending_approval"
            assert admin_req_resp.json()["data"]["tool_name"] == "adjust_vehicle_reserve_price"
            self_app_id = UUID(str(admin_req_resp.json()["data"]["approval_id"]))
            created_approval_ids.append(self_app_id)

            self_decide = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{self_app_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": f"idem-self-{uuid4().hex}",
                },
                json={"decision": "approve"},
            )
            assert self_decide.status_code == 403
            assert self_decide.json()["error"]["code"] == "SELF_APPROVAL_FORBIDDEN"

            # The next request uses the same VIN after the earlier request has expired.
            async with migrator.begin() as conn:
                await conn.execute(
                    text("UPDATE public.agent_tool_approvals "
                         "SET expires_at = now() WHERE id = :id"),
                    {"id": self_app_id},
                )

            # 5. Analyst creates price-adjust request, expired TTL -> 409 APPROVAL_EXPIRED
            exp_req_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={
                    "instruction": (
                        f"将车辆 {vin} 拍卖保留价调整为 166000 元，原因：过期测试"
                    )
                },
            )
            assert exp_req_resp.status_code == 200, exp_req_resp.text
            exp_app_id = UUID(str(exp_req_resp.json()["data"]["approval_id"]))
            created_approval_ids.append(exp_app_id)
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.agent_tool_approvals "
                        "SET expires_at = now() - interval '1 hour' WHERE id = :aid"
                    ),
                    {"aid": exp_app_id},
                )
            exp_decide = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{exp_app_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": f"idem-exp-{uuid4().hex}",
                },
                json={"decision": "approve"},
            )
            assert exp_decide.status_code == 409
            assert exp_decide.json()["error"]["code"] == "APPROVAL_EXPIRED"

            # 6. Precondition drift before approval -> 409 BUSINESS_STATE_CHANGED
            drift_req_resp = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/run",
                headers={"Authorization": f"Bearer {analyst_tok}"},
                json={
                    "instruction": (
                        f"将车辆 {vin} 拍卖保留价调整为 165000 元，原因：状态变更测试"
                    )
                },
            )
            assert drift_req_resp.status_code == 200, drift_req_resp.text
            drift_app_id = UUID(str(drift_req_resp.json()["data"]["approval_id"]))
            created_approval_ids.append(drift_app_id)

            price_list_resp = await client.get(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent/approvals",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
            assert price_list_resp.status_code == 200, price_list_resp.text
            price_item = next(
                item
                for item in price_list_resp.json()["data"]["items"]
                if item["id"] == str(drift_app_id)
            )
            pr_sum = price_item["review_summary"]
            assert pr_sum["previous_reserve_price_yuan"] is not None
            assert pr_sum["new_reserve_price_yuan"] == 165000.0
            assert pr_sum["price_change_pct"] is not None
            assert pr_sum["state_drifted"] is False

            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.analytics_vehicle_inventory SET reserve_price_yuan = 171111 "
                        "WHERE tenant_id = :tid AND project_id = :pid AND vin = :vin"
                    ),
                    vehicle,
                )
            drift_decide = await client.post(
                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                f"/agent/approvals/{drift_app_id}/decision",
                headers={
                    "Authorization": f"Bearer {admin_tok}",
                    "Idempotency-Key": f"idem-drift-{uuid4().hex}",
                },
                json={"decision": "approve"},
            )
            assert drift_decide.status_code == 409
            assert drift_decide.json()["error"]["code"] == "BUSINESS_STATE_CHANGED"
    finally:
        if created_approval_ids:
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        "DELETE FROM public.after_sales_work_orders "
                        "WHERE approval_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": created_approval_ids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.agent_tool_approvals "
                        "WHERE id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": created_approval_ids},
                )
        async with migrator.begin() as conn:
            await conn.execute(
                text(
                    "DELETE FROM public.analytics_vehicle_inventory "
                    "WHERE tenant_id = :tid AND project_id = :pid AND vin = :vin"
                ),
                vehicle,
            )
        await migrator.dispose()
