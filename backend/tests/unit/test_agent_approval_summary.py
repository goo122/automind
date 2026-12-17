"""Unit tests for agent approval review summary, price delta ratios, and risk hints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.agent.service import build_approval_review_summary


def test_price_adjustment_summary_high_risk_and_drift() -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    summary = build_approval_review_summary(
        tool_name="adjust_vehicle_reserve_price",
        arguments={
            "vin": "lsvam2026e9000102",
            "new_reserve_price_yuan": 140000.0,
            "reason": "电池 SOH 下降",
        },
        precondition={
            "expected_status": "in_stock",
            "expected_reserve_price_yuan": 175000.0,
        },
        vehicle_row={
            "brand": "上汽大众",
            "model_name": "ID.4 X",
            "plate_no": "沪A·EV102",
            "status": "in_auction",
            "reserve_price_yuan": 175000.0,
        },
        status="pending_approval",
        expires_at=now + timedelta(hours=2),
        now=now,
    )
    assert summary.vin == "LSVAM2026E9000102"
    assert summary.vehicle_label == "上汽大众 ID.4 X (沪A·EV102)"
    assert summary.previous_reserve_price_yuan == 175000.0
    assert summary.new_reserve_price_yuan == 140000.0
    assert summary.price_delta_yuan == -35000.0
    assert summary.price_change_pct == -20.0
    assert summary.state_drifted is True
    assert summary.risk_level_tag == "high"
    assert any("15%" in hint for hint in summary.risk_hints)
    assert any("下调保留价" in hint for hint in summary.risk_hints)
    assert any("发生变化" in hint for hint in summary.risk_hints)
    assert any("即将到期" in hint for hint in summary.risk_hints)


def test_work_order_summary_cost_and_priority_thresholds() -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    summary = build_approval_review_summary(
        tool_name="create_after_sales_work_order",
        arguments={
            "vin": "LSVAM2026E9000102",
            "priority": "high",
            "estimated_cost_yuan": 3500.0,
            "description": "三电检测工单",
        },
        precondition={"expected_status": "in_stock"},
        vehicle_row={
            "brand": "上汽大众",
            "model_name": "ID.4 X",
            "plate_no": "沪A·EV102",
            "status": "in_stock",
            "reserve_price_yuan": 175000.0,
        },
        status="pending_approval",
        expires_at=now + timedelta(hours=18),
        now=now,
    )
    assert summary.estimated_cost_yuan == 3500.0
    assert summary.priority == "high"
    assert summary.state_drifted is False
    assert summary.risk_level_tag == "elevated"
    assert any("¥3,500" in hint for hint in summary.risk_hints)
    assert any("优先级：high" in hint for hint in summary.risk_hints)
