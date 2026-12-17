"""Live PostgreSQL coverage for after-sales intake and auction weekly drill-down."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import text

from app.agent.claim_policy import has_clause_text, required_materials, scope_review
from app.analytics.disposition import BEIJING
from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_B1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m8_fixtures,
)
from app.core.config import get_settings
from app.core.db import create_engine
from app.main import create_app

BASE = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
OTHER = f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_B1_ID}"
VIN = "LSVAM2026E9000102"


@asynccontextmanager
async def client_with_lifespan() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(get_settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        yield client


async def login(client: httpx.AsyncClient, index: int) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": DEMO_USERS[index][1],
            "password": DEMO_PASSWORD,
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["data"]["access_token"]}


def test_insights_contributions_and_gaps() -> None:
    from app.analytics.insights import Evidence, diagnose, observation

    day = date(2026, 12, 12)
    previous = day - timedelta(days=30)
    rows = [
        Evidence(
            ref=f"{period}-{i}",
            vin=f"TEST-{i}",
            day=period,
            city="上海" if i < 80 else "北京",
            model=str(i % 3),
            brand=str(i % 7),
            status="completed" if i < count else "unsold",
            amount=None,
        )
        for period, count in ((previous, 82), (day, 74))
        for i in range(100)
    ]
    trend = [
        observation("rate", previous, rows[:100], True),
        observation("rate", day, rows[100:], True),
    ]
    card = diagnose("rate", trend, rows)
    assert card.alert and card.delta == -8
    for groups in card.groups.values():
        assert round(sum(group.delta for group in groups), 2) == -8
        assert sum(group.current for group in groups) == 100
    assert {g.group: g.delta for g in card.groups["city"]} == {"上海": -6, "北京": -2}
    assert card.evidence[-1].vin == "TEST-99"
    trend[0] = observation("rate", previous, rows[:4], True)
    gap = diagnose("rate", trend, rows)
    assert not gap.alert and gap.delta is None and gap.groups["city"][0].delta is None
    assert observation("rate", day, [], False).value is None


async def test_insights_decision_and_followup(monkeypatch) -> None:
    from app.analytics import insights

    class Clock(datetime):
        day_offset = 0

        @classmethod
        def now(cls, tz=None):
            return cls(2032, 1, 2, 12, tzinfo=tz) + timedelta(days=cls.day_offset)

    monkeypatch.setattr(insights, "datetime", Clock)
    path = BASE + "/analytics/insights"
    db = create_engine(get_settings().migrator_database_url)
    ref = "F12-" + uuid4().hex
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.inventory_counts
                (tenant_id,project_id,day,batch_ref,synced_at,units,vehicles)
                SELECT :tid,:pid,:day,:ref,now(),:units,jsonb_agg(jsonb_build_object(
                    'vin','TEST-'||n,'city','上海','model','M','brand','B',
                    'status','in_stock','amount',50000))
                FROM generate_series(1,CAST(:units AS integer)) n
            """),
                [
                    {
                        "tid": TENANT_A_ID,
                        "pid": PROJECT_A1_ID,
                        "day": date(2032, 1, 1) + timedelta(days=i),
                        "ref": ref,
                        "units": n,
                    }
                    for i, n in [(-30, 100), (0, 120), (31, 90)]
                ],
            )
        async with client_with_lifespan() as client:
            admin, analyst, operator, other = await asyncio.gather(
                *(login(client, i) for i in (3, 4, 6, 9))
            )
            response = await client.get(path, headers=admin)
            assert response.status_code == 200, response.text
            data = response.json()["data"]
            stock = next(c for c in data["findings"] if c["metric"] == "stock")
            assert stock["alert"] and stock["delta"] == 20
            assert stock["groups"]["city"][0]["delta"] == 20
            assert len(stock["evidence"]) == 220 and stock["evidence"][0]["ref"] == ref
            assert (await client.get(path, headers=operator)).status_code == 403
            assert (await client.get(path, headers=other)).status_code == 404
            body = {"accepted": True, "metric": "stock", "note": ref, "fingerprint": "0" * 64}
            url = path + "/decisions"
            assert (await client.post(url, headers=admin, json=body)).status_code == 409
            body["fingerprint"] = data["fingerprints"]["stock"]
            created = await client.post(url, headers=admin, json=body)
            assert created.status_code == 200, created.text
            assert (await client.post(url, headers=admin, json=body)).status_code == 409
            review = url + "/stock/2032-01-01/review"
            assert (await client.post(review, headers=analyst)).status_code == 404
            assert (await client.post(review, headers=admin)).status_code == 409
            Clock.day_offset = 31
            reviewed = (await client.post(review, headers=admin)).json()["data"]
            assert float(reviewed["baseline"]) == 120 and float(reviewed["followup"]) == 90
            assert (await client.post(review, headers=admin)).json()["data"] == reviewed
    finally:
        async with db.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.inventory_counts WHERE batch_ref=:ref"), {"ref": ref}
            )
            await conn.execute(
                text("DELETE FROM public.decision_log WHERE note=:ref"), {"ref": ref}
            )
        await db.dispose()


async def test_business_reports() -> None:
    from decimal import Decimal
    from io import BytesIO
    from uuid import UUID
    from zipfile import ZipFile

    import pymupdf

    from app.analytics.reports import TITLES, period

    assert period("monthly", date(2024, 2, 29)) == (date(2024, 2, 1), date(2024, 1, 1))
    path = BASE + "/analytics/reports"
    db = create_engine(get_settings().migrator_database_url)
    ids = []
    try:
        async with client_with_lifespan() as client:
            admin, reader, other = await asyncio.gather(*(login(client, i) for i in (3, 4, 9)))
            for kind in TITLES:
                day = {"weekly": "2026-12-06", "monthly": "2026-11-30"}.get(kind, "2026-12-05")
                body = {"request_id": str(uuid4()), "kind": kind, "end": day}
                res = await client.post(path, json=body, headers=admin)
                assert res.status_code == 200, res.text
                row = res.json()["data"]
                ids.append(UUID(row["id"]))
                assert row["content"]["metrics"]
                if kind == "ai":
                    restricted = path + "/" + row["id"]
                if kind == "weekly":
                    weekly = row
                    repeated = await client.post(path, json=body, headers=admin)
                    assert repeated.json()["data"] == weekly
                    body["request_id"] = str(uuid4())
                    revised = (await client.post(path, json=body, headers=admin)).json()["data"]
                    ids.append(UUID(revised["id"]))
                    assert revised["version"] == row["version"] + 1
            assert (await client.post(path, json=body, headers=reader)).status_code == 403
            url = path + "/" + weekly["id"]
            assert (await client.post(url + "/publish", headers=admin)).status_code == 409
            assert (await client.post(url + "/review", headers=reader)).status_code == 403
            assert (await client.get(url + "/export/md", headers=reader)).status_code == 404
            assert (await client.post(url + "/review", headers=admin)).status_code == 200
            assert (await client.post(url + "/publish", headers=reader)).status_code == 403
            assert (await client.post(url + "/publish", headers=admin)).status_code == 200
            assert (
                await client.get(
                    OTHER + "/analytics/reports/" + weekly["id"] + "/export/md", headers=other
                )
            ).status_code == 404
            md = await client.get(url + "/export/md", headers=reader)
            assert weekly["content"]["summary"] in md.text
            xlsx = await client.get(url + "/export/xlsx", headers=reader)
            with ZipFile(BytesIO(xlsx.content)) as book:
                assert weekly["content"]["summary"] in book.read("xl/sharedStrings.xml").decode()
            pdf = await client.get(url + "/export/pdf", headers=reader)
            with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
                assert "经营周报" in doc[0].get_text()
                assert "来源与口径" in doc[-1].get_text()
            data = (
                await client.get(
                    BASE + "/analytics/dashboard?start=2026-11-30&end=2026-12-06", headers=admin
                )
            ).json()["data"]
            deals = [
                Decimal(r["amount"])
                for r in data["sales"]
                if "2026-11-30" <= r["day"] <= "2026-12-06" and r["status"] == "completed"
            ]
            async with db.connect() as conn:
                raw = await conn.execute(
                    text("""
                    SELECT count(*), coalesce(sum(final_price_yuan),0)
                    FROM public.analytics_auction_deals WHERE project_id=:pid
                    AND deal_status='completed' AND deal_date BETWEEN '2026-11-30' AND '2026-12-06'
                """),
                    {"pid": PROJECT_A1_ID},
                )
            count, total = raw.one()
            saved = {m["name"]: m["value"] for m in weekly["content"]["metrics"]}
            assert len(deals) == count == int(saved["成交量"])
            assert sum(deals) == total == Decimal(saved["成交金额"])
            assert saved["成交金额"] in md.text
            for action in ("review", "publish"):
                assert (
                    await client.post(restricted + "/" + action, headers=admin)
                ).status_code == 200
            assert (await client.get(restricted + "/export/md", headers=reader)).status_code == 404
    finally:
        async with db.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.business_reports WHERE id=ANY(CAST(:ids AS uuid[]))"),
                {"ids": ids},
            )
        await db.dispose()


async def test_report_schedule_retry() -> None:
    from uuid import NAMESPACE_URL, uuid5

    from app.analytics.reports import run_due
    from app.cli.main import PROJECT_A2_ID

    today = datetime.now(BEIJING).date()
    key = uuid5(NAMESPACE_URL, f"automind/{PROJECT_A2_ID}/daily/{today}")
    params = {"pid": PROJECT_A2_ID, "id": key}
    db = create_engine(get_settings().migrator_database_url)
    engine = create_engine(get_settings().database_url)
    worker_engine = create_engine(get_settings().worker_database_url)
    path = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A2_ID}/analytics/reports"
    async with db.connect() as conn:
        assert not await conn.scalar(
            text("SELECT 1 FROM public.report_schedules WHERE project_id=:pid AND kind='daily'"),
            params,
        )
        assert not await conn.scalar(
            text("SELECT 1 FROM public.business_reports WHERE id=:id"), params
        )
    try:
        async with client_with_lifespan() as client:
            admin = await login(client, 3)
            url = path + "/schedule/daily?enabled="
            assert (await client.put(url + "true", headers=admin)).status_code == 200
            for _ in range(2):
                async with db.begin() as conn:
                    await conn.execute(
                        text("""
                        UPDATE public.report_schedules SET next_run=:day
                        WHERE project_id=:pid AND kind='daily'
                    """),
                        {**params, "day": today},
                    )
                await run_due(engine, worker_engine)
                result = (await client.get(path, headers=admin)).json()["data"]
                assert result["schedules"]["daily"] == (today + timedelta(days=1)).isoformat()
                assert result["reports"][0]["id"] == str(key)
                assert (
                    result["reports"][0]["scheduled"] and not result["reports"][0]["published_at"]
                )
            assert (await client.put(url + "false", headers=admin)).status_code == 200
    finally:
        async with db.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.report_schedules WHERE project_id=:pid AND kind='daily'"),
                params,
            )
            await conn.execute(text("DELETE FROM public.business_reports WHERE id=:id"), params)
        await db.dispose()
        await engine.dispose()
        await worker_engine.dispose()


async def test_dashboard_snapshot_and_access() -> None:
    from app.analytics.dashboard import last_year

    assert last_year(date(2024, 2, 29)) == date(2023, 2, 28)
    await _seed_m8_fixtures()
    async with client_with_lifespan() as client:
        admin, analyst, operator, tenant, other = await asyncio.gather(
            *(login(client, i) for i in (3, 4, 6, 2, 9))
        )
        path = BASE + "/analytics/dashboard"
        period = {"start": "2026-11-18", "end": "2026-12-05"}
        response = await client.get(path, headers=admin, params=period)
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["previous"]["end"] == "2026-11-17"
        assert data["annual"]["start"] == "2025-11-18"
        assert data["usage"] is not None and data["budgets"] is None
        assert data["delivery_visible"] and data["claims"]
        assert all(len(r["ref"]) == 5 for r in data["stock"])
        deal = next(r for r in data["sales"] if r["ref"] == "DEAL-2026-A001")
        assert deal["city"] == "上海" and float(deal["amount"]) == 226000
        assert not any(r["ref"].startswith("DEAL-2026-B") for r in data["sales"])
        restricted = (await client.get(path, headers=analyst, params=period)).json()["data"]
        assert restricted["usage"] is None and not restricted["delivery_visible"]
        assert all(r["delivery"] is None for r in restricted["sales"])
        assert (await client.get(path, headers=operator)).status_code == 403
        assert (await client.get(path, headers=other)).status_code == 404
        budget = (await client.get(path, headers=tenant)).json()["data"]
        assert budget["budgets"] is not None and budget["sales"] is None
        invalid = await client.get(
            path, headers=admin, params={"start": "2025-01-01", "end": "2026-12-05"}
        )
        assert invalid.status_code == 422


async def test_dashboard_work_order_clock() -> None:
    db = create_engine(get_settings().migrator_database_url)
    number = "CLOCK-" + uuid4().hex
    try:
        async with db.connect() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.after_sales_work_orders
                (tenant_id,project_id,order_no,vin,issue_type,priority,description,
                 estimated_cost_yuan,created_by,created_at)
                VALUES (:tid,:pid,:number,:vin,'battery_check','normal','看板时长测试',
                        200,:uid,now()-interval '2 hours')
            """),
                {
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A1_ID,
                    "number": number,
                    "vin": VIN,
                    "uid": DEMO_USERS[3][0],
                },
            )
            update = text("""
                UPDATE public.after_sales_work_orders SET status=:status
                WHERE order_no=:number RETURNING closed_at-created_at
            """)
            elapsed = await conn.scalar(update, {"number": number, "status": "closed"})
            assert timedelta(hours=2) <= elapsed < timedelta(hours=2, minutes=1)
            assert await conn.scalar(update, {"number": number, "status": "open"}) is None
            await conn.rollback()
    finally:
        await db.dispose()


def test_patrol_thresholds() -> None:
    from decimal import Decimal

    from app.agent.inbox import trend_task

    def check(metric, current, count=5, covered=True):
        return trend_task(metric, Decimal(100), Decimal(current), 5, count, covered, "测试")

    assert check("rate", 95).high
    assert check("rate", 96) is None
    assert check("rate", 75, covered=False).stage == "verify"
    assert check("claims", 120).high
    assert check("claims", 119) is None
    assert check("claims", 150, 4).stage == "verify"


def test_inbox_boundaries_and_changes() -> None:
    from app.agent.inbox import Receipt, Task, deadline, reconcile

    now = datetime.now(BEIJING)
    for window in (timedelta(days=1), timedelta(hours=2), timedelta(days=7)):
        assert deadline(now, now + window, window) == "open"
        assert deadline(now, now + window - timedelta(seconds=1), window) == "due"
        assert deadline(now, now, window) == "overdue"
    key = "delivery:1"
    task = Task(key=key, title="交割", owner="甲", reference="123", reason="待交割", stage="due")
    kinds = {"delivery"}
    first = reconcile({}, {key: task}, kinds, now, None)
    ack = Receipt(key=key, revision=1)
    read = reconcile(first, {key: task}, kinds, now, ack)
    assert read[key].seen and reconcile(read, {key: task}, kinds, now, ack) == read
    task.owner = "乙"
    changed = reconcile(read, {key: task}, kinds, now, None)
    assert not changed[key].seen and len(changed[key].events) == 3
    missing = reconcile(changed, {}, kinds, now, None)
    assert missing[key].stage == "verify" and not missing[key].link
    assert reconcile(missing, {key: None}, kinds, now, None)[key].stage == "done"
    assert not reconcile(changed, {}, set(), now, None)


async def test_inbox_rule_inputs_and_thresholds() -> None:
    from types import SimpleNamespace as Row
    from unittest.mock import AsyncMock

    from app.access import permissions as perm
    from app.agent.inbox import Receipt, collect, reconcile

    now = datetime.now(BEIJING)
    ctx = Row(
        user_id=uuid4(),
        tenant_id=TENANT_A_ID,
        permissions={perm.PERM_PROJECT_AGENT_WORK_ORDER_APPROVE, perm.PERM_PROJECT_QA_QUERY},
    )
    session = AsyncMock()
    session.execute.side_effect = [
        [
            Row(id=1, order_no="WO-1", created_at=now - timedelta(hours=48), status="open"),
            Row(id=2, order_no="WO-2", created_at=now - timedelta(hours=49), status="open"),
        ],
        [
            Row(id=1, claim_no="C-1", stage="pending_materials", status="open"),
            Row(id=2, claim_no="C-2", stage="recheck", status="open"),
        ],
        [Row(id=1, display_name="制度", effective_to=now + timedelta(days=6))],
        [
            Row(
                id=i,
                requester_user_id=user,
                tool_name="create_after_sales_work_order",
                expires_at=now + timedelta(hours=1),
                status="pending_approval",
                vin=VIN,
            )
            for i, user in enumerate([ctx.user_id, uuid4()])
        ],
    ]
    rows = await collect(session, ctx, now, {"order", "claim", "policy", "approval"})
    assert rows["order:1"] is None and rows["order:2"].stage == "overdue"
    assert rows["claim:1"] and rows["claim:2"] is None
    assert rows["policy:1"].stage == "due"
    assert rows["approval:0"].submitted and not rows["approval:0"].approve
    assert rows["approval:1"].approve and rows["approval:1"].stage == "due"

    key = "budget:daily"
    kinds = {"budget"}

    async def usage(percent):
        budget = Row(
            limit_tokens=100, spent_tokens=percent, limit_cost_micro=None, spent_cost_micro=0
        )
        session.execute.side_effect = [
            Row(one_or_none=lambda: budget if percent is not None else None)
        ]
        return await collect(session, ctx, now, kinds)

    assert (await usage(None))[key].stage == "verify"
    assert (await usage(79))[key] is None
    first = reconcile({}, await usage(80), kinds, now, Receipt(key=key, revision=1))
    second = reconcile(first, await usage(81), kinds, now, None)
    assert second[key].seen and second[key].events == first[key].events
    assert "81%" in second[key].reason


async def test_experience_scope_and_feedback() -> None:
    db = create_engine(get_settings().migrator_database_url)
    key = f"vehicle:{uuid4()}"
    path = BASE + "/inbox"
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.agent_completions(tenant_id,project_id,task_key,revision,
                  label,position,assignee,started,deadline,finished)
                SELECT :tid,:pid,:key,v,'经验验证','analyst',:uid,now()-interval '2 hours',
                  now()+interval '1 hour',now()-(4-v)*interval '1 minute'
                FROM generate_series(1,3) AS v
            """),
                dict(tid=TENANT_A_ID, pid=PROJECT_A1_ID, key=key, uid=DEMO_USERS[4][0]),
            )
        async with client_with_lifespan() as client:
            admin = await login(client, 3)
            user = await login(client, 4)
            body = dict(action="rate", key=key, rating=5, version=1, method="inspection")
            url = path + "/dispatch"
            assert (await client.post(url, headers=user, json=body)).status_code == 403
            invalid = {**body, "method": "payment"}
            assert (await client.post(url, headers=admin, json=invalid)).status_code == 422
            for version in [1, 2]:
                body["version"] = version
                response = await client.post(url, headers=admin, json=body)
                assert response.status_code == 200, response.text
                recs = response.json()["data"]["memory"]["recommendations"]
                assert any(c["key"] == key for r in recs for c in r["references"]) == (version == 2)

        async with client_with_lifespan() as client:

            async def memory(index, base=BASE):
                response = await client.post(
                    base + "/inbox/scan", headers=await login(client, index)
                )
                assert response.status_code == 200, response.text
                return response.json()["data"]["memory"]

            own = await memory(4)
            assert any(c["key"] == key for c in own["history"])
            assert any(r["topic"] == "vehicle" for r in own["recommendations"])
            assert all(not r["references"] for r in own["recommendations"])
            assert key not in str(await memory(9, OTHER))
            assert key not in str(await memory(7))
            body.update(version=3, rating=2)
            result = await client.post(url, headers=await login(client, 3), json=body)
            assert result.status_code == 200, result.text
            assert key not in str(result.json()["data"]["memory"]["recommendations"])
    finally:
        async with db.begin() as conn:
            await conn.execute(
                text("DELETE FROM public.agent_completions WHERE task_key=:key"), dict(key=key)
            )
        await db.dispose()


async def test_dispatch_accept_and_transfer() -> None:
    await _seed_m8_fixtures()
    async with client_with_lifespan() as client:
        admin, operator, other = await asyncio.gather(
            login(client, 3), login(client, 6), login(client, 9)
        )
        path = f"{BASE}/inbox"
        result = await client.post(path + "/scan", headers=admin)
        items = result.json()["data"]["items"]
        task = next(
            t
            for t in items
            if t["key"].startswith("vehicle:") and t["assignment"] == "assigned" and not t["mine"]
        )
        index = next(i for i in (4, 5, 11) if DEMO_USERS[i][2] in task["owner"])
        analyst = await login(client, index)
        body = dict(key=task["key"], version=task["assignment_version"], action="accept")
        url = path + "/dispatch"
        assert (await client.post(url, headers=operator, json=body)).status_code == 403
        assert (
            await client.post(url.replace(BASE, OTHER), headers=other, json=body)
        ).status_code == 409
        db = create_engine(get_settings().migrator_database_url)
        try:
            replies = await asyncio.gather(
                *(client.post(url, headers=analyst, json=body) for _ in range(2))
            )
            assert sorted(r.status_code for r in replies) == [200, 409]
            body.update(action="review", version=body["version"] + 1)
            response = await client.post(url, headers=analyst, json=body)
            assert response.status_code == 200, response.text
            fresh = (await client.post(path + "/scan", headers=admin)).json()["data"]["items"]
            transfer = next(t for t in fresh if t["key"] == task["key"])
            assert transfer["mine"] and transfer["assignment"] == "review"
        finally:
            async with db.begin() as conn:
                await conn.execute(
                    text("""
                    UPDATE public.agent_assignments SET state='assigned',assignee=:uid,
                        revision=revision+1 WHERE tenant_id=:tid AND project_id=:pid
                        AND task_key=:key AND state='review' AND revision=:rev
                    """),
                    dict(uid=DEMO_USERS[index][0], tid=TENANT_A_ID, pid=PROJECT_A1_ID,
                         key=task["key"], rev=task["assignment_version"] + 2),
                )
            await db.dispose()


async def test_inbox_scan_scope_and_idempotence() -> None:
    await _seed_m8_fixtures()
    async with client_with_lifespan() as client:
        admin, operator, other = await asyncio.gather(
            login(client, 3), login(client, 6), login(client, 9)
        )
        path = f"{BASE}/inbox/scan"
        response = await client.post(path, headers=admin)
        assert response.status_code == 200, response.text
        items = response.json()["data"]["items"]
        target = next(t for t in items if t["reference"] == "LSVAM2026EV000107")
        assert "SOH" in target["reason"] and "库龄" in target["reason"]
        assert any(t["title"] == "交割跟进" and t["stage"] == "verify" for t in items)
        assert len({t["key"] for t in items}) == len(items)
        receipt = {"key": target["key"], "revision": target["revision"]}
        responses = await asyncio.gather(*[client.post(path, headers=admin) for _ in range(2)])
        viewed = [
            next(t for t in r.json()["data"]["items"] if t["key"] == target["key"])
            for r in responses
        ]
        assert viewed[0] == viewed[1] == target
        stale = await client.post(path, headers=admin, json={**receipt, "revision": 0})
        assert stale.status_code == 409
        restricted = (await client.post(path, headers=operator)).json()["data"]["items"]
        assert not any(t["approve"] or t["title"] == "制度时效" for t in restricted)
        assert (
            await client.post(path.replace(BASE, OTHER), headers=other, json=receipt)
        ).status_code == 409


def test_policy_dates_scope_and_line_numbers() -> None:
    from app.knowledge.policies import Terms, applies, diff, overlaps, points, validity

    now = datetime.now(BEIJING)
    assert validity(None, now - timedelta(seconds=1), now) == "已失效"
    assert validity(now + timedelta(days=1), None, now) == "未生效"
    assert validity(now, now, now) == "即将失效"
    a = Terms(
        category="交割", tags=["地区:上海", "车型:全车型"], effective_from=now, effective_to=None
    )
    b = a.model_copy(update={"tags": ["地区:北京"]})
    assert not overlaps(a, b)
    assert overlaps(a, a)
    assert not overlaps(
        a, a.model_copy(update={"effective_from": None, "effective_to": now - timedelta(days=1)})
    )
    assert applies(a, now.date(), "A", "上海") == "命中"
    assert not applies(a, now.date(), "A", "广州")
    assert applies(a, now.date(), "A", None) == "待核实"
    edits = diff("旧\n删除\n保留", "新\n保留\n补充")
    assert [(c.kind, c.old_line, c.new_line) for c in edits] == [
        ("修改", 1, 1),
        ("删除", 2, None),
        ("新增", None, 3),
    ]
    assert {
        p.kind for p in points("限 3 个工作日，费用 800 元。\n适用范围：上海。\n需交2份材料")
    } == {"期限", "金额", "范围", "材料"}


async def test_policy_board_preview_and_gaps(monkeypatch) -> None:
    from app.model_gateway.fake_provider import FakeProvider
    from app.model_gateway.gateway import ModelGatewayService

    monkeypatch.setattr(ModelGatewayService, "_build_adapter", lambda *_: FakeProvider())
    path = f"{BASE}/policies"
    async with client_with_lifespan() as client:
        admin, editor, analyst, other = await asyncio.gather(
            *(login(client, n) for n in (3, 6, 4, 9))
        )
        assert (await client.get(path, headers=analyst)).status_code == 403
        result = await client.get(path, headers=editor)
        assert result.status_code == 200, result.text
        docs = result.json()["data"]["editions"]
        manual = next(d for d in docs if d["display_name"] == "拍卖交割手册 2026版")
        version = manual["id"]
        url = f"{path}/versions/{version}"
        assert (await client.get(url.replace(BASE, OTHER), headers=other)).status_code == 404
        original = (await client.get(url, headers=editor)).json()["data"]
        assert "800 元" in original
        draft = {
            "content": "质保范围\n必需材料：保单、行驶证\n赔付 300 元，限 7 天。",
            "category": "warranty",
            "effective_from": "2026-01-01T00:00:00+08:00",
            "effective_to": None,
            "tags": ["地区:全国", "车型:全车型"],
        }
        body = {"base": version, "draft": draft}
        preview = await client.post(path + "/preview", headers=editor, json=body)
        assert preview.status_code == 200, preview.text
        info = preview.json()["data"]
        assert info["changes"] and "金额" in info["summary"]
        assert any(row["number"] == "CLM-2026-A004" for row in info["impacts"])
        assert info["conflicts"]
        assert (await client.get(url, headers=editor)).json()["data"] == original
        draft["effective_to"] = "2025-01-01T00:00:00Z"
        assert (await client.post(path + "/preview", headers=editor, json=body)).status_code == 422

        kb = await client.post(
            BASE + "/knowledge-bases",
            headers={**admin, "Idempotency-Key": uuid4().hex},
            json={"name": "qa-sec-f7-" + uuid4().hex[:12]},
        )
        kb_id = kb.json()["data"]["id"]
        question = "交割付款需要什么材料" + uuid4().hex
        headers = {**admin, "Idempotency-Key": uuid4().hex}
        for _ in range(2):
            answer = await client.post(
                f"{BASE}/knowledge-bases/{kb_id}/query",
                headers=headers,
                json={"question": question},
            )
            assert answer.json()["data"]["status"] == "insufficient_evidence", answer.text
        assert question in (await client.get(path, headers=admin)).text
        queue = await client.get(path, headers=editor)
        assert question not in queue.text
        gap = next(g for g in queue.json()["data"]["gaps"] if g["kb_id"] == kb_id)
        assert gap["topic"] == "付款交割" and gap["hits"] == 1
        resolve = f"{path}/gaps/{kb_id}/resolve"
        params = {"topic": gap["topic"], "hits": 1}
        assert (await client.post(resolve, headers=editor, params=params)).status_code == 200
        assert (await client.post(resolve, headers=editor, params=params)).status_code == 409
        assert not any(
            g["kb_id"] == kb_id
            for g in (await client.get(path, headers=admin)).json()["data"]["gaps"]
        )


def test_warranty_material_rules() -> None:
    assert not has_clause_text("# 售后质保\n## 第一节", "售后质保", "第一节")
    assert not has_clause_text("售后质保", "售后质保", "")
    assert has_clause_text("## 保修\n凭保单办理", "售后质保", "保修")
    assert required_materials("质保申请\n必需材料：电子保单、保养记录、电子保单。") == [
        "电子保单",
        "保养记录",
    ]
    assert required_materials("保养记录供参考，无需提供电子保单。") == []
    assert required_materials("必需材料：电子保单或纸质保单") == []
    assert required_materials("建议材料：维修发票") == []


def test_warranty_scope_requires_explicit_coverage() -> None:
    tags = ["车型:AM-E9", "地区:上海", "地区:杭州"]
    assert scope_review(tags, "am-e9", "杭州") == []
    assert scope_review(tags, "AM-E90", "上海") is None
    assert scope_review(tags, "AM-E9", "北京") is None
    assert scope_review(["车型:全车型", "地区:全国"], "AM-E9", "上海") == []
    assert scope_review([], "AM-E9", "上海") == ["政策未标注车型", "政策未标注地区"]


async def test_warranty_policy_evidence() -> None:
    path = f"{BASE}/after-sales/claims/CLM-2026-A001/policies"
    async with client_with_lifespan() as client:
        operator, auditor, other = await asyncio.gather(
            login(client, 6), login(client, 7), login(client, 9)
        )
        params = {"region": "上海"}
        assert (await client.get(path, headers=operator)).status_code == 422
        assert (await client.get(path, params=params, headers=auditor)).status_code == 403
        isolated = await client.get(path.replace(BASE, OTHER), params=params, headers=other)
        assert isolated.status_code == 404
        result = await client.get(path, params=params, headers=operator)
        assert result.status_code == 200, result.text
        data = result.json()["data"]
        assert data["business_date"] == "2026-11-21"
        assert data["region"] == "上海"
        title = "二手车售后质保、整备翻新与延保服务规范"
        clause = next(c for c in data["clauses"] if c["display_name"] == title)
        assert "政策未标注地区" in clause["review"]
        assert any(
            c["required_materials"] == ["电子保单", "保养记录"]
            for c in data["clauses"]
            if c["display_name"] == title
        )
        source = (
            f"{BASE}/documents/{clause['document_id']}/versions/{clause['version_id']}"
            f"/chunks/{clause['chunk_id']}"
        )
        original = await client.get(source, headers=operator)
        assert original.json()["data"]["content"] == clause["content"]
        past = await client.get(
            path, params=params | {"business_date": "2025-06-01"}, headers=operator
        )
        assert all(c["display_name"] != title for c in past.json()["data"]["clauses"])
        historical = await client.get(
            path, params=params | {"business_date": "2024-06-01"}, headers=operator
        )
        assert any("历史延保政策" in c["content"] for c in historical.json()["data"]["clauses"])
        assert not any("历史延保政策" in c["content"] for c in data["clauses"])


async def test_warranty_review_workflow(monkeypatch) -> None:
    from app.core.errors import AppError
    from app.model_gateway.fake_provider import FakeProvider
    from app.model_gateway.gateway import ModelGatewayService

    db = create_engine(get_settings().migrator_database_url)
    prefix = "F6-" + uuid4().hex[:12]
    path = f"{BASE}/after-sales/claims"
    url = f"{path}/{prefix}0"
    params = {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID, "prefix": prefix}
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.analytics_warranty_claims
                    (tenant_id,project_id,claim_no,vin,model_name,claim_category,
                     claim_amount_yuan,status,reported_at)
                SELECT :tid,:pid,:prefix || i::text,
                       CASE WHEN i <= 2 THEN :prefix ELSE :prefix || i::text END,
                       '测试车型','structural_refund',1000+i*100,
                       CASE WHEN i <= 2 THEN 'open' ELSE 'approved' END,
                       DATE '2026-01-20' - CASE WHEN i = 1 THEN 30 WHEN i = 2 THEN 31 ELSE i END
                FROM generate_series(0,7) AS i
            """),
                params,
            )
        async with client_with_lifespan() as client:
            admin, operator, other = await asyncio.gather(
                login(client, 3), login(client, 6), login(client, 9)
            )

            async def state():
                response = await client.get(url + "/assessment", headers=admin)
                assert response.status_code == 200, response.text
                return response.json()["data"]

            async def submit(actor, data, key=None):
                return await client.post(
                    url + "/reviews",
                    json=data,
                    headers={**actor, "Idempotency-Key": key or str(uuid4())},
                )

            initial = await state()
            assert [d["claim_no"] for d in initial["duplicates"]] == [prefix + "1"]
            assert initial["comparison"]["count"] >= 5
            assert initial["comparison"]["median"] is not None
            assert (await client.get(url + "/assessment", headers=other)).status_code == 404
            monkeypatch.setattr(ModelGatewayService, "_build_adapter", lambda *_: FakeProvider())
            advice = await client.post(url + "/advice", headers=admin)
            assert advice.json()["data"]["model"] == "fake-model-v1", advice.text
            assert "重复" in advice.json()["data"]["suggestions"][0]

            async def unavailable(*args, **kwargs):
                raise AppError(status_code=503, code="UNAVAILABLE", message="offline")

            monkeypatch.setattr(ModelGatewayService, "generate_chat", unavailable)
            fallback = await client.post(url + "/advice", headers=admin)
            assert fallback.json()["data"]["model"] is None
            body = {
                "revision": 0,
                "claim": initial["claim"],
                "action": "return",
                "note": "补交保单",
            }
            assert (await submit(operator, body)).status_code == 403
            assert (await submit(other, body)).status_code == 404
            assert (await submit(admin, body | {"action": "approve"})).status_code == 422
            key = str(uuid4())
            responses = await asyncio.gather(submit(admin, body, key), submit(admin, body, key))
            assert all(r.status_code == 200 for r in responses), responses[0].text
            assert responses[0].json()["data"] == responses[1].json()["data"]
            assert (await submit(admin, body | {"note": "changed"}, key)).status_code == 409
            assert (await submit(admin, body)).status_code == 409
            returned = await state()
            assert returned["claim"]["stage"] == "pending_materials"
            assert len(returned["reviews"]) == 1
            supplement = {
                "revision": 1,
                "action": "resubmit",
                "note": "已交保单",
                "claim": returned["claim"],
            }
            assert (await submit(operator, supplement)).status_code == 200
            current = await state()
            assert current["claim"]["stage"] == "recheck"
            policies = await client.get(
                url + "/policies",
                headers=admin,
                params={"region": "上海", "business_date": "2026-11-21"},
            )
            clause = next(c for c in policies.json()["data"]["clauses"] if c["required_materials"])
            ref = {
                "chunk_id": clause["chunk_id"],
                "confirmed": True,
                "region": "上海",
                "business_date": "2026-11-21",
                "materials": dict.fromkeys(clause["required_materials"], "missing"),
            }
            final = {
                "revision": 2,
                "action": "approve",
                "note": "已核对原件和条款",
                "claim": current["claim"],
                "citation": ref,
            }
            assert (await submit(admin, final)).status_code == 422
            async with db.connect() as conn:
                heading = await conn.scalar(
                    text("""
                    SELECT id FROM document_chunks WHERE version_id=:version
                    AND trim(content) = '# 二手车售后质保、整备翻新与延保服务规范' LIMIT 1
                """),
                    {"version": clause["version_id"]},
                )
            assert heading is not None
            invalid_ref = ref | {"chunk_id": str(heading), "materials": {}}
            assert (await submit(admin, final | {"citation": invalid_ref})).status_code == 409
            ref["materials"] = dict.fromkeys(clause["required_materials"], "verified")
            assert (
                await submit(admin, final | {"citation": ref | {"chunk_id": str(uuid4())}})
            ).status_code == 409
            approved = await submit(admin, final)
            assert approved.status_code == 200, approved.text
            assert (await submit(admin, final)).status_code == 409
            done = await state()
            assert done["claim"]["status"] == "approved"
            assert len(done["reviews"]) == 3
            assert done["reviews"][0]["source"]["version_id"] == clause["version_id"]
            assert done["reviews"][0]["request_id"]
            url = f"{path}/{prefix}1"
            second = await state()
            reject = final | {
                "claim": second["claim"],
                "revision": 0,
                "action": "reject",
                "note": "不在保障范围",
            }
            assert (await submit(admin, reject)).status_code == 200
            assert (await state())["claim"]["status"] == "rejected"
            report = await client.get(path, headers=admin, params={"search": prefix})
            counts = {r["status"]: r["count"] for r in report.json()["data"]["distribution"]}
            assert counts == {"approved": 6, "rejected": 1, "open": 1}
    finally:
        async with db.begin() as conn:
            target = " WHERE project_id=:pid AND tenant_id=:tid AND starts_with(claim_no,:prefix)"
            await conn.execute(
                text(
                    "DELETE FROM claim_reviews WHERE claim_id IN "
                    "(SELECT id FROM analytics_warranty_claims" + target + ")"
                ),
                params,
            )
            await conn.execute(text("DELETE FROM analytics_warranty_claims" + target), params)
        await db.dispose()


async def test_warranty_claims_and_vehicle_file() -> None:
    await _seed_m8_fixtures()
    path = f"{BASE}/after-sales/claims"
    async with client_with_lifespan() as client:
        operator, auditor, other = await asyncio.gather(
            login(client, 6), login(client, 7), login(client, 9)
        )
        assert (await client.get(path, headers=auditor)).status_code == 403
        assert (await client.get(path, headers=other)).status_code == 404
        first = await client.get(path, headers=operator)
        assert first.json()["data"]["items"]
        params = {
            "search": VIN.lower(),
            "status": "approved",
            "min_amount": "14800",
            "max_amount": "14800",
            "start_date": "2026-11-21",
            "end_date": "2026-11-21",
        }
        result = await client.get(path, headers=operator, params=params)
        assert result.status_code == 200, result.text
        data = result.json()["data"]
        assert [row["claim_no"] for row in data["items"]] == ["CLM-2026-A001"]
        assert not data["has_more"]
        for exclusion in (
            {"min_amount": "14800.01"},
            {"max_amount": "14799.99"},
            {"start_date": "2026-11-22"},
            {"end_date": "2026-11-20"},
        ):
            response = await client.get(
                path, headers=operator, params={"search": "CLM-2026-A001", **exclusion}
            )
            assert response.json()["data"]["items"] == []
        for change in ({"status": "open"}, {"page": "2"}, {"search": "CLM-2026-B001"}):
            response = await client.get(path, headers=operator, params=params | change)
            assert response.json()["data"]["items"] == []
        isolated = await client.get(path.replace(BASE, OTHER), headers=other, params=params)
        assert isolated.json()["data"]["items"] == []
        for invalid in ({"min_amount": "14801"}, {"end_date": "2026-11-20"}, {"page": "0"}):
            response = await client.get(path, headers=operator, params=params | invalid)
            assert response.status_code == 422
        history = await client.get(f"{BASE}/after-sales/vehicles/{VIN}", headers=operator)
        vehicle = history.json()["data"]["vehicle"]
        assert vehicle["vin"] == VIN and vehicle["mileage_km"] >= 0
        assert vehicle["condition_grade"] in ("A", "B", "C", "D")


async def test_delivery_tracking_and_completion() -> None:
    await _seed_m8_fixtures()
    db = create_engine(get_settings().migrator_database_url)
    deal = uuid4()
    number = f"DEL-{deal.hex[:10]}"
    today = datetime.now(BEIJING).date()
    path = f"{BASE}/delivery"
    url = f"{path}/{deal}"
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO analytics_auction_deals (id,tenant_id,project_id,deal_no,vin,brand,
                    model_name,fuel_type,region,reserve_price_yuan,final_price_yuan,
                    deal_status,deal_date)
                VALUES (:id,:tid,:pid,:number,:vin,'测试','甲','ev','上海',90,100,'completed',:day)
            """),
                {
                    "id": deal,
                    "tid": TENANT_A_ID,
                    "pid": PROJECT_A1_ID,
                    "number": number,
                    "vin": VIN,
                    "day": today - timedelta(days=5),
                },
            )
        async with client_with_lifespan() as client:
            operator, admin, analyst, other = await asyncio.gather(
                login(client, 6), login(client, 3), login(client, 4), login(client, 9)
            )
            assert (await client.get(path, headers=analyst)).status_code == 403

            async def items(view: str) -> list[dict]:
                result = await client.get(
                    path, headers=operator, params={"search": number, "view": view}
                )
                assert result.status_code == 200, result.text
                return result.json()["data"]["items"]

            assert len(await items("untracked")) == 1

            async def task(receipt=None):
                response = await client.post(f"{BASE}/inbox/scan", headers=operator, json=receipt)
                assert response.status_code == 200, response.text
                return next(
                    t for t in response.json()["data"]["items"] if t["key"] == f"delivery:{deal}"
                )

            initial = await task()
            assert initial["stage"] == "verify"
            ack = {"key": initial["key"], "revision": initial["revision"]}
            read = await task(ack)
            assert read["seen"] and await task(ack) == read
            assert not await items("overdue")
            body = {
                "revision": 0,
                "vin": VIN,
                "amount": "100",
                "paid": "40.15",
                "payment_ref": "P-1",
                "due_date": (today - timedelta(days=1)).isoformat(),
                "finish": False,
                "materials": [{"name": "交割确认函", "status": "missing", "reference": ""}],
            }
            assert (
                await client.put(url.replace(BASE, OTHER), headers=other, json=body)
            ).status_code == 404
            simultaneous = await asyncio.gather(
                *[client.put(url, headers=operator, json=body) for _ in range(2)]
            )
            assert sorted(r.status_code for r in simultaneous) == [200, 409]
            assert (await items("overdue"))[0]["paid"] == "40.15"
            alert = await task()
            assert alert["stage"] == "overdue" and alert["high"] and not alert["seen"]
            assert alert["owner"] == "operator_a1"
            assert len(await items("missing")) == 1
            body.update(revision=1, finish=True, paid="100")
            assert (await client.put(url, headers=admin, json=body)).status_code == 422
            body.update(finish=False, due_date=today.isoformat())
            assert (await client.put(url, headers=admin, json=body)).status_code == 200
            assert (await items("today"))[0]["stage"] == "documents"
            assert (await task())["stage"] == "due"
            assert not await items("overdue")
            body.update(
                revision=2,
                finish=True,
                materials=[{"name": "交割确认函", "status": "verified", "reference": "F-1"}],
            )
            assert (await client.put(url, headers=admin, json=body)).status_code == 200
            assert (await items("finished"))[0]["owner_name"] == "operator_a1"
            closed = await task()
            assert closed["stage"] == "done" and not closed["actionable"]
            assert await task() == closed
            assert not await items("missing")
            assert (await client.put(url, headers=admin, json=body)).status_code == 409
    finally:
        async with db.begin() as conn:
            await conn.execute(text("DELETE FROM delivery_records WHERE deal_id=:id"), {"id": deal})
            await conn.execute(
                text("""UPDATE public.task_inboxes SET items=items - CAST(:key AS text)
                    WHERE tenant_id=:tid AND project_id=:pid"""),
                {"key": f"delivery:{deal}", "tid": TENANT_A_ID, "pid": PROJECT_A1_ID},
            )
            await conn.execute(
                text("DELETE FROM analytics_auction_deals WHERE id=:id"), {"id": deal}
            )
        await db.dispose()


async def test_operator_intake_reuses_approval_and_prevents_duplicate_incident() -> None:
    await _seed_m8_fixtures()
    description = f"工单试点测试。换桩后仍可复现充电问题。{uuid4().hex}"
    db = create_engine(get_settings().migrator_database_url)
    payload = {
        "vin": VIN.lower(),
        "issue_type": "battery_check",
        "priority": "normal",
        "description": description,
        "estimated_cost_yuan": "103.25",
    }
    history_path = f"{BASE}/after-sales/vehicles/{VIN}"
    submit_path = f"{BASE}/after-sales/work-orders"
    try:
        async with client_with_lifespan() as client:
            operator, admin, other_admin = await asyncio.gather(
                login(client, 6),
                login(client, 3),
                login(client, 9),
            )
            assert (
                await client.post(
                    f"{BASE}/agent/run", headers=operator, json={"instruction": "查找当前工单"}
                )
            ).status_code == 403
            initial = await client.get(history_path, headers=operator)
            assert initial.status_code == 200, initial.text
            assert initial.json()["data"]["vehicle"]["vin"] == VIN
            assert initial.json()["data"]["claims"]
            deal = f"{BASE}/after-sales/vehicles/DEAL-2026-A006?reference_type=deal"
            linked = await client.get(deal, headers=operator)
            assert linked.json()["data"]["vehicle"]["vin"] == VIN
            assert (
                await client.get(deal.replace(BASE, OTHER), headers=other_admin)
            ).status_code == 404
            assert (
                await client.get(history_path.replace(BASE, OTHER), headers=other_admin)
            ).status_code == 404
            assert (
                await client.post(submit_path, headers=operator, json=payload)
            ).status_code == 428
            equal = await asyncio.gather(
                *[
                    client.post(
                        submit_path,
                        headers={**operator, "Idempotency-Key": str(uuid4())},
                        json=payload,
                    )
                    for _ in range(2)
                ]
            )
            assert sorted(r.status_code for r in equal) == [201, 409], [r.text for r in equal]
            success = next(response for response in equal if response.status_code == 201)
            assert next(r for r in equal if r.status_code == 409).json()["error"]["code"] == (
                "WORK_ORDER_DUPLICATE"
            )
            approval_id = success.json()["data"]["approval_id"]
            key = success.request.headers["Idempotency-Key"]
            own = (await client.get(history_path, headers=operator)).json()["data"]
            assert "battery_check" in own["pending_issue_types"]
            assert next(x for x in own["my_requests"] if x["approval_id"] == approval_id)[
                "status"
            ] == ("pending_approval")
            assert all(x["description"] != description for x in own["orders"])
            admin_history = (await client.get(history_path, headers=admin)).json()["data"]
            assert all(x["approval_id"] != approval_id for x in admin_history["my_requests"])

            decision_path = f"{BASE}/agent/approvals/{approval_id}/decision"
            assert (
                await client.post(
                    decision_path,
                    headers={**operator, "Idempotency-Key": key},
                    json={"decision": "approve"},
                )
            ).status_code == 403
            approved = await client.post(
                decision_path,
                headers={**admin, "Idempotency-Key": str(uuid4())},
                json={"decision": "approve"},
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["data"]["status"] == "approved_executed"
            replay = await client.post(
                submit_path, headers={**operator, "Idempotency-Key": key}, json=payload
            )
            assert replay.json()["data"]["status"] == "approved_executed"
            again = await client.post(
                submit_path, headers={**operator, "Idempotency-Key": str(uuid4())}, json=payload
            )
            assert again.json()["error"]["code"] == "WORK_ORDER_DUPLICATE"
            final = (await client.get(history_path, headers=operator)).json()["data"]
            orders = [order for order in final["orders"] if order["approval_id"] == approval_id]
            assert len(orders) == 1 and orders[0]["estimated_cost_yuan"] == 103.25
            order = f"{BASE}/after-sales/vehicles/{orders[0]['order_no']}?reference_type=order"
            linked = (await client.get(order, headers=operator)).json()["data"]
            assert linked["vehicle"]["vin"] == VIN
            assert linked["orders"][0]["estimated_cost_yuan"] == 103.25
            assert (
                await client.get(order.replace(BASE, OTHER), headers=other_admin)
            ).status_code == 404
            assert (
                orders[0]["order_no"]
                == next(r for r in final["my_requests"] if r["approval_id"] == approval_id)[
                    "order_no"
                ]
            )
    finally:
        try:
            async with db.begin() as conn:
                await conn.execute(
                    text(
                        "DELETE FROM public.after_sales_work_orders "
                        "WHERE description = :description"
                    ),
                    {"description": description},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.agent_tool_approvals "
                        "WHERE arguments_json->>'description' = :description"
                    ),
                    {"description": description},
                )
        finally:
            await db.dispose()


async def test_weekly_coverage_delta_dimensions_and_matching_detail() -> None:
    await _seed_m8_fixtures()
    db = create_engine(get_settings().migrator_database_url)
    prefix = f"WEEK-{uuid4().hex[:10]}"
    end = date(2025, 2, 16)  # Pick two complete weeks outside the built-in fixture's date range.
    now = datetime.now(BEIJING)
    try:
        async with db.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO public.analytics_auction_deals (
                    tenant_id, project_id, deal_no, vin, brand, model_name, fuel_type,
                    region, reserve_price_yuan, final_price_yuan, deal_status, deal_date
                ) VALUES (:tid, :pid, :deal_no, :vin, '试点品牌', :model, 'ev', :region,
                          150000, :final, :status, :day)
            """),
                [
                    {
                        "tid": tid,
                        "pid": pid,
                        "deal_no": f"{prefix}-{i}",
                        "vin": VIN,
                        "model": "甲" if region == "试点市甲" else "乙",
                        "region": region,
                        "status": status,
                        "day": end - timedelta(days=lag),
                        "final": 159000 if status == "completed" else None,
                    }
                    for i, (tid, pid, region, status, lag) in enumerate(
                        (
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市甲", "completed", 13),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市甲", "completed", 7),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市乙", "completed", 7),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市乙", "cancelled", 8),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市甲", "unsold", 6),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市甲", "unsold", 0),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市乙", "completed", 0),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市乙", "completed", 2),
                            (TENANT_A_ID, PROJECT_A1_ID, "试点市乙", "completed", -1),
                            (TENANT_B_ID, PROJECT_B1_ID, "试点市甲", "completed", 0),
                        )
                    )
                ],
            )
        async with client_with_lifespan() as client:
            analyst, admin, operator = await asyncio.gather(
                login(client, 4),
                login(client, 3),
                login(client, 6),
            )
            url = f"{BASE}/analytics/auction-weekly"
            params = {"week_end": end.isoformat()}
            assert (await client.get(url, params=params, headers=operator)).status_code == 403
            uncovered = await client.get(url, params=params, headers=analyst)
            assert uncovered.status_code == 200, uncovered.text
            assert uncovered.json()["data"]["change_pp"] is None
            confirmation = await client.put(
                f"{BASE}/vehicles/disposition-batch",
                headers=admin,
                json={
                    "batch_ref": prefix,
                    "inventory_as_of": now.date().isoformat(),
                    "deals_from": (end - timedelta(days=13)).isoformat(),
                    "deals_through": end.isoformat(),
                    "synced_at": now.isoformat(),
                },
            )
            assert confirmation.status_code == 200, confirmation.text
            response = await client.get(url, params=params, headers=analyst)
            assert response.status_code == 200, response.text
            report = response.json()["data"]
            assert report["current"]["total"] == report["previous"]["total"] == 4
            assert report["current"]["completion_rate_pct"] == 50.0
            assert report["previous"]["completion_rate_pct"] == 75.0
            assert report["change_pp"] == -25.0
            assert report["groups"][0]["region"] == "试点市甲"
            assert [r["contribution_pp"] for r in report["groups"]] == [-50, 25]
            model_report = await client.get(
                url, params={**params, "dimension": "model"}, headers=analyst
            )
            assert model_report.json()["data"]["groups"][0]["model_name"] == "甲"
            detail = await client.get(
                f"{url}/deals",
                headers=analyst,
                params={**params, "region": "试点市甲", "period": "current", "limit": 1},
            )
            assert detail.status_code == 200, detail.text
            assert detail.json()["data"]["has_more"] is True
            assert detail.json()["data"]["items"][0]["deal_no"] == f"{prefix}-5"
            previous = await client.get(
                f"{url}/deals",
                headers=analyst,
                params={
                    **params,
                    "brand": "试点品牌",
                    "model_name": "甲",
                    "period": "previous",
                },
            )
            assert {r["deal_no"] for r in previous.json()["data"]["items"]} == {
                f"{prefix}-0",
                f"{prefix}-1",
            }
            wrong_date = await client.get(url, params={"week_end": "2025-02-15"}, headers=analyst)
            assert wrong_date.json()["error"]["code"] == "WEEK_END_INVALID"
    finally:
        try:
            async with db.begin() as conn:
                await conn.execute(
                    text("DELETE FROM public.inventory_counts WHERE batch_ref = :ref"),
                    {"ref": prefix},
                )
                await conn.execute(
                    text("DELETE FROM public.vehicle_disposition_batches WHERE batch_ref = :ref"),
                    {"ref": prefix},
                )
                await conn.execute(
                    text("DELETE FROM public.analytics_auction_deals WHERE deal_no LIKE :prefix"),
                    {"prefix": prefix + "-%"},
                )
        finally:
            await db.dispose()
