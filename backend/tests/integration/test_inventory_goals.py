import asyncio
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.access.permissions import PROJECT_ROLE_PERMISSIONS
from app.access.service import VerifiedContext
from app.agent import goals, inbox
from app.agent.dispatch import DispatchAction, dispatch
from app.agent.goals import InventoryGoal, measure, run_due
from app.analytics.disposition import BEIJING
from app.cli.main import DEMO_USERS, PROJECT_A1_ID, PROJECT_A2_ID, TENANT_A_ID
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork, create_engine, create_session_factory
from tests.integration.test_business_followup import BASE, OTHER, client_with_lifespan, login


def test_goal_adjustment_and_resolution():
    today = datetime.now(BEIJING).date()
    goal = InventoryGoal(id=uuid4(), percent=20, days=30, due=today)
    measure(goal, today, 0, "none")
    assert goal.baseline is None and goal.gap
    measure(goal, today, 31, "initial")
    assert goal.target == 24 and goal.due == today + timedelta(days=7)
    measure(goal, goal.due, 31, "late")
    assert goal.status == "behind" and goal.due == today + timedelta(days=10)
    measure(goal, goal.due, 23, "early")
    assert goal.status == "tracking" and goal.due == today + timedelta(days=17)
    measure(goal, goal.end, 25, "final")
    assert goal.status == "missed"


def test_percentage_floor_and_recovery():
    today = datetime.now(BEIJING).date()
    goal = InventoryGoal(id=uuid4(), metric="rate", days=14, percent=80, due=today)
    measure(goal, today, 0, "0/10")
    measure(goal, goal.due, 30, "3/10")
    assert goal.history[-1].expected == 40 and goal.status == "behind"
    measure(goal, goal.end, 80, "8/10")
    assert goal.status == "achieved"


@pytest.mark.parametrize(("project", "slots"), [(PROJECT_A1_ID, 4), (PROJECT_A2_ID, 1)])
async def test_multi_goal_dispatch(project, slots):
    db = create_engine(get_settings().database_url)
    uid, email, name = DEMO_USERS[3]
    ctx = VerifiedContext(
        user_id=uid,
        session_id=uuid4(),
        username=name,
        email=email,
        tenant_id=TENANT_A_ID,
        project_id=project,
        tenant_role="tenant_member",
        project_role="project_admin",
        is_platform_admin=False,
        permissions=PROJECT_ROLE_PERMISSIONS["project_admin"],
    )
    try:
        async with ScopedUnitOfWork(
            create_session_factory(db), user_id=uid, tenant_id=TENANT_A_ID, project_id=project
        ) as uow:
            session = uow.session
            # Isolate pre-existing demo goals within this rollback-only test transaction.
            sandbox = await session.begin_nested()
            await session.execute(
                text("""
                UPDATE public.inventory_goals SET next_run=NULL,
                    data=data || '{"status":"canceled","gap":""}'::jsonb
                WHERE next_run IS NOT NULL
            """)
            )
            created = {}
            for metric in goals.METRICS:
                goal = await goals.create(
                    session, ctx, goals.GoalInput(metric=metric, days=30, percent=20)
                )
                created[metric] = goal.id
                await session.execute(
                    text("""
                    UPDATE public.inventory_goals SET data=data || '{"gap":"test"}'::jsonb
                        || jsonb_build_object('status',CAST(:status AS text))
                    WHERE id=:id
                """),
                    dict(id=goal.id, status="behind" if metric == "rate" else "waiting"),
                )
            board = await inbox.scan(session, ctx)
            assert set(created.values()) <= {g.id for g in board.goals}
            items = [i for i in board.items if i.link in {str(v) for v in created.values()}]
            assert len(items) == 4
            assigned = [i for i in items if i.assignment]
            assert len(assigned) == slots
            assert any(i.link == str(created["rate"]) for i in assigned)
            assert all("排队中" in i.owner for i in items if not i.assignment)
            rows = (
                (
                    await session.execute(
                        text("""
                SELECT assignee FROM public.agent_assignments
                WHERE state <> 'done' AND task_key=ANY(CAST(:keys AS text[]))
            """),
                        dict(keys=[i.key for i in items]),
                    )
                )
                .scalars()
                .all()
            )
            assert len(set(rows)) == len(rows) == len(assigned)
            again = await inbox.scan(session, ctx)
            assert {i.key: i.assignment_version for i in items} == {
                i.key: i.assignment_version for i in again.items if i.key in {t.key for t in items}
            }
            await goals.advance(session, created["rate"], cancel=True)
            after = await inbox.scan(session, ctx)
            assert (
                next(t for t in after.items if t.key == f"rate_goal:{created['rate']}").stage
                == "done"
            )
            assert sum(
                i.assignment != ""
                for i in after.items
                if i.link in {str(v) for v in created.values()}
            ) == min(3, len(assigned))
            await sandbox.rollback()
            await session.rollback()
    finally:
        await db.dispose()


@pytest.mark.parametrize("accepted", [False, True])
async def test_goal_specialist_capacity(monkeypatch, accepted):
    """Only an admin and an operator are available. The admin alone can review claims."""
    db = create_engine(get_settings().database_url)
    uid, email, name = DEMO_USERS[3]
    ctx = VerifiedContext(
        user_id=uid,
        session_id=uuid4(),
        username=name,
        email=email,
        tenant_id=TENANT_A_ID,
        project_id=PROJECT_A1_ID,
        tenant_role="tenant_member",
        project_role="project_admin",
        is_platform_admin=False,
        permissions=PROJECT_ROLE_PERMISSIONS["project_admin"],
    )
    stock, claim = f"goal:{uuid4()}", f"claim_goal:{uuid4()}"
    try:
        async with ScopedUnitOfWork(
            create_session_factory(db), user_id=uid, tenant_id=TENANT_A_ID, project_id=PROJECT_A1_ID
        ) as uow:
            session = uow.session
            execute = session.execute
            available = {uid}

            async def staffed(statement, *args, **kwargs):
                result = await execute(statement, *args, **kwargs)
                if "app_dispatch_members()" in str(statement):
                    return [m for m in result if m.uid in available]
                return result

            monkeypatch.setattr(session, "execute", staffed)

            async def scan(keys, action=None):
                tasks = {
                    k: inbox.Task(
                        key=k,
                        title="跟进",
                        owner="业务",
                        reference=k,
                        reason="核验",
                        high=k == stock,
                    )
                    for k in keys
                }
                await dispatch(session, ctx, tasks, action, datetime.now(BEIJING))
                return tasks

            first = (await scan([stock]))[stock]
            assert first.mine
            if accepted:
                await scan(
                    [stock],
                    DispatchAction(key=stock, version=first.assignment_version, action="accept"),
                )
            available.add(DEMO_USERS[6][0])
            items = await scan([stock, claim])
            if accepted:
                assert items[stock].mine and items[stock].assignment == "accepted"
                assert "排队中" in items[claim].owner
            else:
                assert items[claim].mine and not items[stock].mine
                assert items[stock].assignment_version > first.assignment_version
                assert DEMO_USERS[6][2] in items[stock].owner
            again = await scan([stock, claim])
            assert again == items
            await session.rollback()
    finally:
        await db.dispose()


async def test_background_goal_due_and_scope():
    db = create_engine(get_settings().migrator_database_url)
    api = create_engine(get_settings().database_url)
    worker = create_engine(get_settings().worker_database_url)
    path = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A2_ID}/agent/goals"
    body = dict(days=30, percent=20)
    ids = []
    batch = "goal-" + uuid4().hex
    end = datetime.now(BEIJING).date() - timedelta(days=1)
    try:
        async with client_with_lifespan() as client:
            admin, operator, other = await asyncio.gather(
                login(client, 3), login(client, 6), login(client, 9)
            )
            assert (
                await client.post(BASE + "/agent/goals", headers=operator, json=body)
            ).status_code == 403
            created = await client.post(path, headers=admin, json=body)
            assert created.status_code == 200, created.text
            key = UUID(created.json()["data"]["id"])
            ids.append(key)
            assert (await client.post(path, headers=admin, json=body)).status_code == 409
            assert (
                await client.post(OTHER + f"/agent/goals/{key}/cancel", headers=other)
            ).status_code == 409
            assert (await client.post(path + f"/{key}/cancel", headers=admin)).json()["data"][
                "status"
            ] == "canceled"
            created = await client.post(path, headers=admin, json=body)
            key = UUID(created.json()["data"]["id"])
            ids.append(key)
        goal = InventoryGoal(id=key, days=30, percent=20, due=end)
        measure(goal, end - timedelta(days=30), 20, "start")
        goal.due = end
        async with db.begin() as conn:
            await conn.execute(
                text("""
                UPDATE public.inventory_goals SET data=CAST(:data AS jsonb),next_run=now()
                WHERE id=:id
            """),
                dict(id=key, data=goal.model_dump_json()),
            )
        await run_due(api, worker)
        async with db.begin() as conn:
            data = await conn.scalar(
                text("SELECT data FROM public.inventory_goals WHERE id=:id"), dict(id=key)
            )
            assert data["gap"] and data["status"] == "tracking"
            await conn.execute(
                text("""
                INSERT INTO public.inventory_counts
                  (tenant_id,project_id,day,batch_ref,synced_at,units,aged)
                VALUES (:tid,:pid,:day,:batch,now(),20,16)
            """),
                dict(tid=TENANT_A_ID, pid=PROJECT_A2_ID, day=end, batch=batch),
            )
            await conn.execute(
                text("UPDATE public.inventory_goals SET next_run=now() WHERE id=:id"), dict(id=key)
            )
        await asyncio.gather(run_due(api, worker), run_due(api, worker))
        async with db.connect() as conn:
            final = (
                await conn.execute(
                    text("SELECT data,next_run FROM public.inventory_goals WHERE id=:id"),
                    dict(id=key),
                )
            ).one()
            assert final.next_run is None and final.data["status"] == "achieved"
            assert len(final.data["history"]) == 2
    finally:
        async with db.begin() as conn:
            for key in ids:
                await conn.execute(
                    text("DELETE FROM public.inventory_goals WHERE id=:id"), dict(id=key)
                )
            await conn.execute(
                text("DELETE FROM public.inventory_counts WHERE batch_ref=:batch"),
                dict(batch=batch),
            )
        for engine in (db, api, worker):
            await engine.dispose()
