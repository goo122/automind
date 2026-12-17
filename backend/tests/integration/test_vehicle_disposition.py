"""Vehicle disposition across real PostgreSQL roles and the existing approval service."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from app.agent import inventory_workflow as flow
from app.analytics.disposition import BEIJING
from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_B1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m2_fixtures,
)
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.errors import AppError
from app.main import create_app
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import ModelGatewayService


def test_inventory_intent_and_boundaries() -> None:
    def parse(q: str):
        return flow.parse_inventory(flow.InventoryInput(instruction=q))

    assert parse("查库存").minimum_days == 30
    assert parse("查库存满30天").intent == "查询"
    assert parse("查库存不低于30天").minimum_days == 30
    example = parse("找出库存超过 30 天、电池健康度低于 85% 的新能源车辆，结合历史成交给出处理建议")
    assert example.minimum_days == 31 and example.soh_below == 85
    assert example.intent == "分析" and example.fuel == "new"
    assert parse("为VIN ABC-123申请调价至12万元").intent == "办理"
    assert parse("为VIN ABC-123申请调价至16.85万元").price == 168500
    assert parse("分析压库超过30天的车辆和近90天成交").minimum_days == 31
    assert parse("根据成交单号 AB-123 分析库存").deal_no == "AB-123"
    confirmed = flow.InventoryInput(instruction="给这辆车调价", confirmed_vin="LSVAM2026EV000107")
    assert flow.parse_inventory(confirmed).exact_vin == confirmed.confirmed_vin
    with pytest.raises(AppError):
        flow.parse_inventory(
            confirmed.model_copy(update={"instruction": "调价 VIN LSVAM2026E9000102"})
        )
    for instruction in ("给这辆车调价", "库存SOH低于多少", "库存低于10天", "库存SOH低于120%"):
        with pytest.raises(AppError, match=".+"):
            parse(instruction)


async def test_disposition_coverage_evidence_and_controlled_price_approval(monkeypatch) -> None:
    await _seed_m2_fixtures()
    settings = get_settings()
    db = create_engine(settings.migrator_database_url)
    api_db = create_engine(settings.database_url)
    app = create_app(settings)
    app.state.db_engine = api_db
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
    other = f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}"
    prefix = f"DISP-{uuid4().hex[:8].upper()}"
    vin = "L" + uuid4().hex[:16].upper()
    now = datetime.now(BEIJING)
    today = now.date()
    window = today - timedelta(days=89)
    try:
        async with db.begin() as conn:
            policy = dict(
                (
                    await conn.execute(
                        text("""
                SELECT c.document_id, c.version_id, c.id AS chunk_id
                FROM public.document_chunks c
                JOIN public.documents d ON d.id = c.document_id
                    AND d.published_version_id = c.version_id
                JOIN public.document_builds b ON b.id = c.build_id AND b.is_selected
                WHERE d.tenant_id = :tid AND d.project_id = :pid
                  AND d.title = '拍卖交割手册' AND d.status = 'active'
                ORDER BY c.chunk_index LIMIT 1
            """),
                        {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID},
                    )
                )
                .mappings()
                .one()
            )
            await conn.execute(
                text("""
                INSERT INTO public.analytics_vehicle_inventory (
                    tenant_id, project_id, vin, brand, model_name, model_year, fuel_type,
                    mileage_km, condition_grade, reserve_price_yuan, inventory_days,
                    region, status, battery_soh
                ) VALUES (:tid, :pid, :vin, 'Disposition', :name, 2026, 'ev', 12000, 'A',
                          :price, :days, '试点区域', :status, 85)
            """),
                [
                    {
                        "tid": tid,
                        "pid": pid,
                        "vin": code,
                        "name": prefix,
                        "price": price,
                        "days": days,
                        "status": status,
                    }
                    for tid, pid, code, price, days, status in (
                        (TENANT_A_ID, PROJECT_A1_ID, vin, 179000, 30, "in_stock"),
                        (TENANT_A_ID, PROJECT_A1_ID, f"{prefix}-B", 100000, 29, "in_stock"),
                        (TENANT_A_ID, PROJECT_A1_ID, f"{prefix}-C", 100000, 41, "sold"),
                        (TENANT_B_ID, PROJECT_B1_ID, vin, 99000, 30, "in_stock"),
                    )
                ],
            )
            await conn.execute(
                text("""
                INSERT INTO public.analytics_auction_deals (
                    tenant_id, project_id, deal_no, vin, brand, model_name, fuel_type,
                    region, reserve_price_yuan, final_price_yuan, deal_status, deal_date
                ) VALUES (:tid, :pid, :deal_no, :vin, 'Disposition', :name, 'ev', :region,
                          150000, :final, :status, :day)
            """),
                [
                    {
                        "tid": tid,
                        "pid": pid,
                        "deal_no": f"{prefix}-{label}",
                        "vin": code,
                        "name": prefix,
                        "region": region,
                        "final": final,
                        "status": status,
                        "day": day,
                    }
                    for label, tid, pid, code, region, final, status, day in (
                        ("U1", TENANT_A_ID, PROJECT_A1_ID, vin, "试点区域", None, "unsold", window),
                        ("U2", TENANT_A_ID, PROJECT_A1_ID, vin, "试点区域", None, "unsold", today),
                        (
                            "U0",
                            TENANT_A_ID,
                            PROJECT_A1_ID,
                            vin,
                            "试点区域",
                            None,
                            "unsold",
                            window - timedelta(days=1),
                        ),
                        (
                            "C0",
                            TENANT_A_ID,
                            PROJECT_A1_ID,
                            vin,
                            "试点区域",
                            None,
                            "cancelled",
                            today,
                        ),
                        ("OWN", TENANT_A_ID, PROJECT_A1_ID, vin, "试点区域", 1, "completed", today),
                        (
                            "OTHER",
                            TENANT_A_ID,
                            PROJECT_A1_ID,
                            f"{prefix}-X",
                            "外区",
                            1,
                            "completed",
                            today,
                        ),
                        (
                            "PRIVATE",
                            TENANT_B_ID,
                            PROJECT_B1_ID,
                            f"{prefix}-X",
                            "试点区域",
                            1,
                            "completed",
                            today,
                        ),
                        *(
                            (
                                str(i),
                                TENANT_A_ID,
                                PROJECT_A1_ID,
                                f"{prefix}-SALE{i}",
                                "试点区域",
                                price,
                                "completed",
                                today,
                            )
                            for i, price in enumerate(range(150000, 200000, 10000))
                        ),
                    )
                ],
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:

            async def login(index: int) -> dict[str, str]:
                response = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": DEMO_USERS[index][1],
                        "password": DEMO_PASSWORD,
                    },
                )
                assert response.status_code == 200, response.text
                return {"Authorization": "Bearer " + response.json()["data"]["access_token"]}

            admin, analyst, operator, other_admin = await asyncio.gather(
                login(3),
                login(4),
                login(6),
                login(9),
            )
            evidence_path = f"{base}/vehicles/{vin.lower()}/disposition-evidence"
            submit_path = f"{base}/agent/price-adjustments"
            draft = {
                "vin": vin,
                "expected_status": "in_stock",
                "reason": "核对同类成交后申请调价",
                "expected_reserve_price_yuan": "179000.00",
                "new_reserve_price_yuan": "168000.50",
                "policy_reference": {key: str(value) for key, value in policy.items()},
            }
            uncovered = await client.get(evidence_path, headers=operator)
            assert uncovered.status_code == 200, uncovered.text
            assert uncovered.json()["data"]["vehicle"]["unsold_count"] is None
            premature = await client.post(
                submit_path, headers={**analyst, "Idempotency-Key": f"early-{prefix}"}, json=draft
            )
            assert premature.json()["error"]["code"] == "DISPOSITION_EVIDENCE_INCOMPLETE"

            batch = {
                "batch_ref": prefix,
                "inventory_as_of": today.isoformat(),
                "deals_from": window.isoformat(),
                "deals_through": today.isoformat(),
                "synced_at": now.isoformat(),
            }
            batch_path = f"{base}/vehicles/disposition-batch"
            assert (await client.put(batch_path, headers=operator, json=batch)).status_code == 403
            confirmed = await client.put(batch_path, headers=admin, json=batch)
            assert confirmed.status_code == 200, confirmed.text
            with monkeypatch.context() as patch:
                patch.setattr(ModelGatewayService, "_build_adapter",
                              lambda self, profile: FakeProvider(dimension=1024))
                planned = await client.post(
                    f"{base}/agent/plan", headers=analyst,
                    json={"instruction": f"{vin} 参考同城成交，申请下调底价到16.8万元"},
                )
            assert planned.status_code == 200, planned.text
            plan = planned.json()["data"]
            assert plan["status"] == "draft", plan
            assert plan["price_adjustment"]["evidence_hash"]
            assert float(plan["price_adjustment"]["new_reserve_price_yuan"]) == 168000
            candidates = (
                await client.get(
                    f"{base}/vehicles/disposition-candidates",
                    headers=operator,
                    params={"search": prefix},
                )
            ).json()["data"]
            assert [row["vin"] for row in candidates["items"]] == [vin]
            assert candidates["items"][0]["unsold_count"] == 2
            report = (await client.get(f"{base}/analytics/insights", headers=admin)).json()["data"]
            risk = next(item for item in report["risks"] if item["vin"] == vin)
            assert risk["samples"] == 5 and float(risk["median"]) == 170000
            assert risk["factors"] == {"库龄": 20, "价格": 10, "流拍": 20, "车况": 0}
            assert risk["points"] == 50
            found = (await client.get(evidence_path, headers=analyst)).json()["data"]
            assert found["comparables"]["count"] == 5
            assert found["comparables"]["median_yuan"] == "170000.00"
            runs = f"{base}/agent/inventory-runs"

            async def start(instruction):
                result = await client.post(runs, headers=analyst, json={"instruction": instruction})
                assert result.status_code == 200, result.text
                return runs + "/" + result.json()["data"]["id"]

            async def advance(url, revision, chosen=None):
                result = await client.post(
                    url + "/advance", headers=analyst, json={"revision": revision, "vin": chosen}
                )
                assert result.status_code == 200, result.text
                return result.json()["data"]

            strict = await start(f"库存超过30天 VIN {vin}")
            assert not (await advance(strict, 0))["candidates"]["items"]
            for limit, expected in ((85, 0), (86, 1)):
                filtered = await start(f"库存 SOH低于{limit}% VIN {vin}")
                assert len((await advance(filtered, 0))["candidates"]["items"]) == expected
            order = await start(f"查询库存成交单号 {prefix}-U1")
            assert (await advance(order, 0))["candidates"]["items"][0]["vin"] == vin
            url = await start("分析库存满30天，地区:试点区域")
            assert (await client.get(url, headers=admin)).status_code == 404
            assert (
                await client.get(url.replace(base, other), headers=other_admin)
            ).status_code == 404
            screened = await advance(url, 0)
            assert screened["selected"]["vin"] == vin
            assert (await advance(url, 0)) == screened

            async def timeout(*args):
                raise TimeoutError

            with monkeypatch.context() as patch:
                patch.setattr(flow, "pricing_policy", timeout)
                failed = await advance(url, 1)
                assert failed["status"] == "failed"
                assert [t["attempts"] for t in failed["steps"]] == [1, 1, 2, 0, 0]
            restored = (await client.get(url, headers=analyst)).json()["data"]
            assert restored == failed
            recovered = await advance(url, 2)
            assert [t["attempts"] for t in recovered["steps"]] == [1, 1, 3, 0, 0]
            assert (await advance(url, 3))["status"] == "running"
            finished = await advance(url, 4)
            assert finished["status"] == "complete" and "170000" in finished["draft"]
            assert finished["evidence"]["can_submit"]
            assert (await advance(url, 5)) == finished

            async def updated_policy(*args):
                return [
                    flow.DispositionPolicyEvidence(
                        **policy,
                        display_name="已更新的定价制度",
                        version_no=999,
                    )
                ]

            with monkeypatch.context() as patch:
                patch.setattr(flow, "pricing_policy", updated_policy)
                stale = await client.get(url, headers=analyst)
                assert (
                    stale.status_code == 409 and stale.json()["error"]["code"] == "SOURCE_CHANGED"
                )
                assert "draft" not in stale.json()

            init = flow.InventoryWorkflow.__init__

            def revoked(self, factory, ctx):
                init(
                    self,
                    factory,
                    replace(ctx, permissions=ctx.permissions - {flow.PERM_PROJECT_KB_READ}),
                )

            with monkeypatch.context() as patch:
                patch.setattr(flow.InventoryWorkflow, "__init__", revoked)
                assert (await client.get(url, headers=analyst)).status_code == 403
            draft["evidence_hash"] = finished["evidence_hash"]
            invalid = await client.post(
                submit_path,
                headers={**analyst, "Idempotency-Key": uuid4().hex},
                json=draft | {"evidence_hash": "0" * 64},
            )
            assert invalid.status_code == 409
            assert (
                await client.get(
                    f"{base}/vehicles/auction-deals/{prefix}-PRIVATE", headers=operator
                )
            ).status_code == 404
            scoped = (
                await client.get(evidence_path.replace(base, other), headers=other_admin)
            ).json()["data"]
            assert scoped["vehicle"]["reserve_price_yuan"] == "99000.00"
            assert scoped["coverage"]["batch"] is None

            assert (await client.post(submit_path, headers=analyst, json=draft)).status_code == 428
            stale_policy = await client.post(
                submit_path,
                headers={**analyst, "Idempotency-Key": f"stale-source-{prefix}"},
                json={
                    **draft,
                    "policy_reference": {
                        **draft["policy_reference"],
                        "chunk_id": str(uuid4()),
                    },
                },
            )
            assert stale_policy.json()["error"]["code"] == "SOURCE_CHANGED"
            assert (
                await client.post(
                    submit_path,
                    headers={**operator, "Idempotency-Key": f"operator-{prefix}"},
                    json=draft,
                )
            ).status_code == 403
            simultaneous = await asyncio.gather(
                *[
                    client.post(
                        submit_path, headers={**analyst, "Idempotency-Key": key}, json=draft
                    )
                    for key in (f"one-{prefix}", f"two-{prefix}")
                ]
            )
            assert sorted(item.status_code for item in simultaneous) == [201, 409]
            winner = next(item for item in simultaneous if item.status_code == 201)
            key = winner.request.headers["Idempotency-Key"]
            approval_id = winner.json()["data"]["approval_id"]
            replay = await client.post(
                submit_path, headers={**analyst, "Idempotency-Key": key}, json=draft
            )
            assert replay.json()["data"]["approval_id"] == approval_id
            changed = await client.post(
                submit_path,
                headers={**analyst, "Idempotency-Key": key},
                json={**draft, "new_reserve_price_yuan": "169000.00"},
            )
            assert changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            approval_path = f"{base}/agent/approvals/{approval_id}"
            approval = (await client.get(approval_path, headers=admin)).json()["data"]
            assert approval["disposition_evidence"]["batch_ref"] == prefix
            assert approval["disposition_evidence"]["policy"]["chunk_id"] == str(policy["chunk_id"])
            assert approval["review_summary"]["current_reserve_price_yuan"] == 179000
            assert (
                await client.get(approval_path.replace(base, other), headers=other_admin)
            ).status_code == 404

            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    UPDATE public.analytics_vehicle_inventory SET status = 'in_auction'
                    WHERE tenant_id = :tid AND project_id = :pid AND vin = :vin
                """),
                    {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "vin": vin},
                )
            changed = await client.post(
                f"{approval_path}/decision",
                headers={**admin, "Idempotency-Key": f"status-{prefix}"},
                json={"decision": "approve"},
            )
            assert changed.json()["error"]["code"] == "BUSINESS_STATE_CHANGED"
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    UPDATE public.analytics_vehicle_inventory
                    SET status = 'in_stock', reserve_price_yuan = 179000.01
                    WHERE tenant_id = :tid AND project_id = :pid AND vin = :vin
                """),
                    {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "vin": vin},
                )
            conflict = await client.post(
                f"{approval_path}/decision",
                headers={**admin, "Idempotency-Key": f"drift-{prefix}"},
                json={"decision": "approve"},
            )
            assert conflict.json()["error"]["code"] == "BUSINESS_STATE_CHANGED"
            rejected = await client.post(
                f"{approval_path}/decision",
                headers={**admin, "Idempotency-Key": f"reject-{prefix}"},
                json={"decision": "reject", "note": "车辆价格已更新"},
            )
            assert rejected.json()["data"]["status"] == "rejected"

            submitted = await client.post(
                submit_path,
                headers={**analyst, "Idempotency-Key": f"retry-{prefix}"},
                json={**draft, "expected_reserve_price_yuan": "179000.01", "evidence_hash": None},
            )
            assert submitted.status_code == 201, submitted.text
            final_id = submitted.json()["data"]["approval_id"]
            approved = await client.post(
                f"{base}/agent/approvals/{final_id}/decision",
                headers={**admin, "Idempotency-Key": f"approve-{prefix}"},
                json={"decision": "approve"},
            )
            assert approved.json()["data"]["status"] == "approved_executed"
            final = (await client.get(evidence_path, headers=analyst)).json()["data"]
            assert final["vehicle"]["reserve_price_yuan"] == "168000.50"
    finally:
        try:
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    DELETE FROM public.inventory_runs WHERE project_id=:pid AND
                        (state->'criteria'->>'exact_vin'=:vin OR state->'criteria'->>'deal_no'=:deal
                         OR state->'selected'->>'vin'=:vin)
                """),
                    {"pid": PROJECT_A1_ID, "vin": vin, "deal": prefix + "-U1"},
                )
                await conn.execute(
                    text("DELETE FROM public.inventory_counts WHERE batch_ref = :ref"),
                    {"ref": prefix},
                )
                await conn.execute(
                    text("DELETE FROM public.vehicle_disposition_batches WHERE batch_ref = :ref"),
                    {"ref": prefix},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.agent_tool_approvals "
                        "WHERE arguments_json->>'vin' = :vin"
                    ),
                    {"vin": vin},
                )
                await conn.execute(
                    text("DELETE FROM public.analytics_auction_deals WHERE model_name = :name"),
                    {"name": prefix},
                )
                await conn.execute(
                    text("DELETE FROM public.analytics_vehicle_inventory WHERE model_name = :name"),
                    {"name": prefix},
                )
        finally:
            await api_db.dispose()
            await db.dispose()
