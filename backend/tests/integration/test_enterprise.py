"""F14 synthetic enterprise acceptance in an isolated temporary project."""

import asyncio
import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text

from app.cli.main import DEMO_USERS, TENANT_A_ID
from app.core.config import get_settings
from app.core.db import create_engine

from .test_business_followup import BASE, client_with_lifespan, login

BATCHES = json.loads(
    (Path(__file__).resolve().parents[3] / "docs/pilot/F14_mock.json").read_text(encoding="utf-8")
)


async def test_enterprise_roundtrip() -> None:
    pid = uuid4()
    db = create_engine(get_settings().migrator_database_url)
    params = {"tid": TENANT_A_ID, "pid": pid, "reader": DEMO_USERS[4][0]}
    root = f"/api/v1/tenants/{TENANT_A_ID}/projects/{pid}"
    url = root + "/enterprise"
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.projects(id,tenant_id,name,description,status)
                VALUES (:pid,:tid,:name,'F14','active')
            """),
                {**params, "name": "F14-" + pid.hex[:10]},
            )
            for i, role in [(3, "project_admin"), (4, "analyst")]:
                await conn.execute(
                    text("""
                    INSERT INTO public.project_memberships(tenant_id,project_id,user_id,role,status)
                    VALUES (:tid,:pid,:user,:role,'active')
                """),
                    {**params, "user": DEMO_USERS[i][0], "role": role},
                )
        async with client_with_lifespan() as client:
            admin, reader = await asyncio.gather(login(client, 3), login(client, 4))

            async def push(rows, first=1, status=200):
                res = await client.post(
                    url + "/sync",
                    json={"version": "1", "first": first, "rows": rows},
                    headers=admin,
                )
                assert res.status_code == status, res.text
                return res.json().get("data")

            assert (
                await client.post(url + "/sync", json=BATCHES[0], headers=reader)
            ).status_code == 403
            for batch in BATCHES:
                rows = batch["rows"]
                assert (await push(rows))["applied"] == 1
                assert (await push(rows))["repeated"] == 1
                stream = rows[0]["stream"]
                source = (
                    json.dumps(rows[0], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                res = await client.get(url + "/balance/" + stream, headers=admin)
                assert res.status_code == 200, res.text
                assert res.json()["data"] == {
                    "cursor": 1,
                    "count": 1,
                    "digest": sha256(source.encode()).hexdigest(),
                    "differences": [],
                }
            view = (await client.get(url, headers=admin)).json()["data"]
            assert len(view["rows"]) == 11 and all(r["matched"] for r in view["rows"])
            other = (await client.get(BASE + "/enterprise", headers=admin)).json()["data"]
            assert not any(
                r["received_at"] == view["rows"][0]["received_at"] for r in other["rows"]
            )
            vehicle = BATCHES[0]["rows"][0]
            await push([{**vehicle, "battery_soh": 120}], 2, 422)
            await push([{**vehicle, "inventory_days": 31}], 1, 409)
            await push([vehicle], 3, 409)
            deal = BATCHES[1]["rows"][0]
            await push([{**deal, "final_price_yuan": None}], 2, 422)
            await push(
                [{**deal, "external_id": "F14-A2"}, {**deal, "vin": "LSVAM2026TEST0015"}], 2, 409
            )
            assert (await client.get(url + "/balance/auction.result", headers=admin)).json()[
                "data"
            ]["count"] == 1
            sold = {**vehicle, "status": "sold"}
            assert (await push([vehicle, sold])) == {"cursor": 2, "applied": 1, "repeated": 1}
            board = (
                await client.get(
                    root + "/analytics/dashboard?start=2026-12-01&end=2026-12-03", headers=admin
                )
            ).json()["data"]
            assert board["sales"][0]["ref"] == "F14-A1" and not board["stock"]
            assert board["claims"][0]["ref"] == "F14-W1"
            async with db.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.analytics_vehicle_inventory SET inventory_days=42 "
                        "WHERE project_id=:pid"
                    ),
                    params,
                )
            assert (await client.get(url + "/balance/dms.vehicle", headers=admin)).json()["data"][
                "differences"
            ] == [vehicle["external_id"]]
            await push([sold], 3, 409)
            profile = BATCHES[-1]["rows"][0]
            assert (await client.get(url + "/messages", headers=reader)).json()["data"][
                "external_id"
            ] == "EMP14"
            assert (await client.get(url + "/messages", headers=admin)).status_code == 403
            await push([{**profile, "role": "project_admin"}], 2, 409)
            await push(
                [
                    {
                        **profile,
                        "role": "project_admin",
                        "user_id": str(DEMO_USERS[3][0]),
                        "external_id": "ADMIN14",
                    }
                ],
                2,
            )
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    INSERT INTO public.agent_tool_approvals
                      (tenant_id,project_id,requester_user_id,tool_name,risk_level,request_id)
                    VALUES (:tid,:pid,:reader,'create_work_order','write','F14')
                """),
                    params,
                )
            reports = root + "/analytics/reports"
            draft = (
                await client.post(
                    reports,
                    headers=admin,
                    json={"kind": "daily", "end": "2026-12-01", "request_id": str(uuid4())},
                )
            ).json()["data"]["id"]
            messages = (await client.get(url + "/messages", headers=admin)).json()["data"]
            assert messages["tasks"] and messages["approvals"] and not messages["reports"]
            for action in ("review", "publish"):
                res = await client.post(reports + "/" + draft + "/" + action, headers=admin)
                assert res.status_code == 200
            messages = (await client.get(url + "/messages", headers=reader)).json()["data"]
            assert messages["reports"] == [draft] and not messages["approvals"]
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    UPDATE public.project_memberships SET role='operator'
                    WHERE project_id=:pid AND user_id=:reader
                """),
                    params,
                )
            assert (await client.get(url + "/messages", headers=reader)).status_code == 403
            follow = BATCHES[3]["rows"][0]
            body = {
                "id": str(uuid4()),
                "external_id": "F14-C1",
                "expected": 1,
                "target": "contacted",
            }
            endpoint = url + "/writes"
            assert (await client.post(endpoint, json=body, headers=reader)).status_code == 403

            async def write(b):
                return await client.post(endpoint, json=b, headers=admin)

            first, again = await asyncio.gather(write(body), write(body))
            assert first.status_code == 200 and first.json()["data"] == again.json()["data"]
            assert (await write({**body, "id": str(uuid4())})).status_code == 409
            assert (await client.get(url + "/pending", headers=admin)).json()["data"][0][
                "id"
            ] == body["id"]
            path = endpoint + "/" + body["id"]
            error = {"attempt": 1, "error": "TIMEOUT"}
            assert (
                await client.post(path + "/failure", json=error, headers=admin)
            ).status_code == 200
            assert not (await client.get(url + "/pending", headers=admin)).json()["data"]
            assert (await client.post(path + "/retry?attempt=1", headers=admin)).json()["data"][
                "attempts"
            ] == 2
            assert (
                await client.post(path + "/failure", json=error, headers=admin)
            ).status_code == 409
            ack = {**follow, "status": "contacted", "receipt": body["id"]}
            await push([{**ack, "receipt": str(uuid4())}], 2, 409)
            await push([ack], 2)
            assert (await push([ack], 2))["repeated"] == 1
            assert (await write(body)).json()["data"]["state"] == "confirmed"
            close = {**body, "id": str(uuid4()), "target": "closed"}
            assert (await write(close)).status_code == 409
            close["expected"] = 2
            assert (await write(close)).status_code == 200
            await push([{**follow, "status": "contacted", "next_contact": "2026-12-20"}], 3)
            assert (await write(close)).json()["data"]["state"] == "conflict"
    finally:
        async with db.begin() as conn:
            for table in (
                "enterprise_events",
                "agent_tool_approvals",
                "business_reports",
                "crm_outbox",
                "analytics_warranty_claims",
                "analytics_auction_deals",
                "analytics_vehicle_inventory",
                "project_memberships",
            ):
                await conn.execute(
                    text(f"DELETE FROM public.{table} WHERE project_id=:pid"), params
                )
            await conn.execute(text("DELETE FROM public.projects WHERE id=:pid"), params)
        await db.dispose()
