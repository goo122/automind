from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import DBAPIError

from app.access import permissions as perm
from app.agent import coordinator
from app.analytics.dashboard import BoardPeriod, BoardRow, Dashboard

PERMISSIONS = frozenset(
    {
        perm.PERM_PROJECT_META_READ,
        perm.PERM_PROJECT_QA_QUERY,
        perm.PERM_PROJECT_KB_READ,
        perm.PERM_PROJECT_DISPOSITION_READ,
    }
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("confirmed", "status", "expand"),
    [
        (True, "unsold", True),
        (False, "unsold", False),
        (True, "completed", False),
        (True, "", False),
    ],
)
async def test_adapt_to_evidence(monkeypatch, confirmed, status, expand):
    today = date.today()
    yesterday = today - timedelta(days=1)
    current = BoardPeriod(start=today, end=today, confirmed=confirmed)
    previous = BoardPeriod(start=yesterday, end=yesterday, confirmed=True)
    rows = [BoardRow(ref="A", city="杭州", day=yesterday, status="completed")]
    if status:
        rows.append(BoardRow(ref="B", city="杭州", day=today, status=status))
    board = Dashboard(
        current=current, previous=previous, annual=previous, as_of=datetime.now(), sales=rows
    )
    monkeypatch.setattr(coordinator, "dashboard", AsyncMock(return_value=board))
    plan = await coordinator.coordinate(AsyncMock(), PERMISSIONS, "排查本月成交率下降原因")
    assert [s.module for s in plan.steps] == ["sales", "diagnosis"] + (
        ["inventory"] if expand else []
    )
    if expand:
        assert "杭州" in plan.steps[1].detail and "100.00 个百分点" in plan.steps[1].detail
        assert plan.steps[-1].instruction == "分析库存满30天的车辆"
    conditional = await coordinator.coordinate(
        AsyncMock(), PERMISSIONS, "若成交率下降，分析积压库存并生成周报"
    )
    assert any(s.module == "inventory" for s in conditional.steps) == expand
    assert not any(s.proposal for s in conditional.steps)
    unsupported = await coordinator.coordinate(
        AsyncMock(), PERMISSIONS, "若成交率下降超过5%，分析库存"
    )
    assert unsupported.steps[-1].module == "clarify"
    assert not any(s.instruction for s in unsupported.steps)


@pytest.mark.asyncio
async def test_snapshot_failure_preserves_only_independent_work(monkeypatch):
    monkeypatch.setattr(coordinator, "dashboard", AsyncMock(side_effect=TimeoutError))
    session = AsyncMock()
    independent = await coordinator.coordinate(session, PERMISSIONS, "检查成交率，分析积压库存")
    assert [s.module for s in independent.steps] == ["sales", "inventory"]
    assert "暂停归因" in independent.steps[0].detail
    gated = await coordinator.coordinate(session, PERMISSIONS, "如果成交率下降，分析积压库存")
    assert [s.module for s in gated.steps] == ["sales", "clarify"]
    canceled = TimeoutError()
    monkeypatch.setattr(canceled, "sqlstate", "57014", raising=False)
    fault = DBAPIError(None, None, canceled)
    monkeypatch.setattr(coordinator, "dashboard", AsyncMock(side_effect=fault))
    assert (
        await coordinator.coordinate(session, PERMISSIONS, "检查成交率，分析积压库存")
        == independent
    )
    monkeypatch.setattr(canceled, "sqlstate", "42501")
    with pytest.raises(DBAPIError):
        await coordinator.coordinate(session, PERMISSIONS, "检查成交率，分析积压库存")


@pytest.mark.asyncio
async def test_explicit_modules_and_permissions():
    goal = "分析积压库存，生成经营周报"
    denied = await coordinator.coordinate(AsyncMock(), frozenset(), goal)
    assert all(not (s.instruction or s.proposal) for s in denied.steps)
    allowed = await coordinator.coordinate(
        AsyncMock(), PERMISSIONS | {perm.PERM_PROJECT_MEMBER_MANAGE_REGULAR}, goal
    )
    assert [s.module for s in allowed.steps] == ["inventory", "report"]
    proposal = allowed.steps[-1].proposal
    assert proposal and proposal.kind == "weekly" and proposal.end.weekday() == 6
    unknown = await coordinator.coordinate(AsyncMock(), PERMISSIONS, "帮忙看看")
    assert unknown.steps[0].module == "clarify"
    linked = await coordinator.coordinate(AsyncMock(), PERMISSIONS, "分析积压库存并查理赔")
    assert [s.module for s in linked.steps] == ["inventory", "vehicle"]
    assert linked.steps[-1].from_inventory
