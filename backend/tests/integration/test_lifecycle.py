from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app.access.permissions import PROJECT_ROLE_PERMISSIONS
from app.access.service import VerifiedContext
from app.agent import inbox
from app.agent.dispatch import DispatchAction, timing
from app.analytics.disposition import BEIJING
from app.cli.main import DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork, create_engine, create_session_factory
from app.core.errors import AppError


def test_deadline_boundaries():
    start = datetime.now(BEIJING)
    for priority, hours in ((1, 4), (2, 8), (3, 24)):
        end = start + timedelta(hours=hours)
        assert timing(start, start, priority) == (end, 0)
        assert timing(start, start + timedelta(hours=hours * 0.75), priority) == (end, 1)
        assert timing(start, end, priority) == (end, 2)


@pytest.mark.asyncio
async def test_lifecycle(monkeypatch):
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
    start = datetime.now(BEIJING)
    key = "vehicle:" + str(uuid4())
    other = "vehicle:" + str(uuid4())
    elapsed = 0

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start + timedelta(hours=elapsed)

    async def collect(*args):
        return {
            k: inbox.Task(key=k, title="巡检", reference=k, owner="运营", reason="测试", high=True)
            if elapsed < boundary
            else None
            for k, boundary in ((key, 9), (other, 2))
        }

    monkeypatch.setattr(inbox, "collect", collect)
    monkeypatch.setattr(inbox, "datetime", Clock)
    try:
        async with ScopedUnitOfWork(
            create_session_factory(db), user_id=uid, tenant_id=TENANT_A_ID, project_id=PROJECT_A1_ID
        ) as uow:

            async def item():
                return next(t for t in (await inbox.scan(uow.session, ctx)).items if t.key == key)

            first = await item()
            assert not first.mine and first.priority == 2
            elapsed = 6
            warned = await item()
            assert warned.level == 1 and warned.revision == (await item()).revision
            elapsed = 8
            escalated = await item()
            assert escalated.mine and escalated.level == 2 and escalated.assignment == "review"
            assert first.deadline == escalated.deadline
            elapsed = 9
            assert (await item()).stage == "done"
            board = await inbox.scan(uow.session, ctx)
            assert not any(r.key == key for r in board.reviews)
            record = next(r for r in board.reviews if r.key == other)
            vote = DispatchAction(action="rate", key=other, version=record.version, rating=5)
            rated = await inbox.scan(uow.session, ctx, action=vote)
            assert all(r.key != other for r in rated.reviews)
            assert any(r.role == "analyst" and r.ratings for r in rated.stats)
            with pytest.raises(AppError) as err:
                await inbox.scan(uow.session, ctx, action=vote)
            assert err.value.status_code == 409
            await uow.session.rollback()
    finally:
        await db.dispose()
