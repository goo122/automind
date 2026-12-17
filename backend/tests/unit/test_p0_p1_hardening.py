"""Unit tests for P0/P1 security, PDF wrapping, and session factory caching."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pymupdf

from app.access.permissions import PERM_PROJECT_DELIVERY
from app.agent.inbox import InboxItem, Receipt, Task, reconcile
from app.agent.service import AGENT_TOOLS
from app.analytics.report_export import download
from app.analytics.reports import BusinessReport, ReportContent, ReportMetric
from app.core.db import create_engine, create_session_factory
from app.model_gateway.fake_provider import FakeProvider


def test_create_session_factory_caches_per_engine() -> None:
    engine_a = create_engine("postgresql+asyncpg://user:pwd@localhost:5432/db_a")
    engine_b = create_engine("postgresql+asyncpg://user:pwd@localhost:5432/db_b")
    assert create_session_factory(engine_a) is create_session_factory(engine_a)
    assert create_session_factory(engine_a) is not create_session_factory(engine_b)


def test_pdf_export_wraps_long_lines_and_paginates() -> None:
    long_line = "华东新能源拍卖成交率与库龄联动风险核查：" + "建议优先核对电池衰减与流拍记录，" * 8
    metrics = [
        ReportMetric(name=f"指标{i}", unit="台", value="12", previous="10") for i in range(1, 35)
    ]
    report = BusinessReport(
        id=uuid4(),
        kind="weekly",
        period_end=date(2026, 12, 6),
        version=1,
        author=uuid4(),
        generated_at=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
        scheduled=False,
        reviewer=None,
        reviewed_at=None,
        publisher=None,
        published_at=None,
        content=ReportContent(
            title="经营周报",
            start=date(2026, 11, 30),
            previous_start=date(2026, 11, 23),
            summary="指标1 12台，共 34 项指标。",
            metrics=metrics,
            analysis=[long_line for _ in range(10)],
            risks=["风险核对项"],
            actions=["跟进处理项"],
            sources=["来源说明"],
        ),
    )
    response = download(report, "pdf")
    assert response.media_type == "application/pdf"
    with pymupdf.open(stream=bytes(response.body), filetype="pdf") as doc:
        assert len(doc) >= 2
        extracted = "\n".join(page.get_text() for page in doc)
        assert "经营周报" in extracted
        assert "来源与口径" in extracted
        assert "流拍记录" in extracted


def test_query_delivery_status_tool_and_routing() -> None:
    spec = next((t for t in AGENT_TOOLS if t.name == "query_delivery_status"), None)
    assert spec is not None
    assert spec.risk_level == "read"
    assert spec.required_permission == PERM_PROJECT_DELIVERY

    provider = FakeProvider()
    payload = provider._deterministic_agent("<instruction>查询当前逾期交割单</instruction>")
    assert payload["tool_name"] == "query_delivery_status"
    args = payload["arguments"]
    assert isinstance(args, dict)
    assert args["status"] == "overdue"


def test_inbox_reconcile_batch_receipts() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    sources: dict[str, Task | None] = {
        "vehicle:v1": Task(
            key="vehicle:v1", title="库存", reference="VIN1", owner="运营", reason="满30天"
        ),
        "delivery:d1": Task(
            key="delivery:d1", title="交割", reference="DEAL-1", owner="交割", reason="逾期"
        ),
    }
    first = reconcile({}, sources, {"vehicle", "delivery"}, now)
    assert first["vehicle:v1"].seen is False
    assert first["delivery:d1"].seen is False

    # Mark one item seen ahead of time, then acknowledge batch including stale/already-seen entries
    existing = dict(first)
    existing["vehicle:v1"] = InboxItem(**{**first["vehicle:v1"].model_dump(), "seen": True})
    updated = reconcile(
        existing,
        sources,
        {"vehicle", "delivery"},
        now,
        receipts=[
            Receipt(key="vehicle:v1", revision=1),
            Receipt(key="delivery:d1", revision=1),
            Receipt(key="delivery:missing", revision=99),
        ],
    )
    assert updated["vehicle:v1"].seen is True
    assert updated["delivery:d1"].seen is True
    assert updated["delivery:d1"].events[-1].note == "我已知悉，等待原单处理"
