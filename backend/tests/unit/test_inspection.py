"""Check the supported report template and ambiguous OCR input."""

import pytest

from app.core.errors import AppError
from app.knowledge.inspection import parse_inspection


def test_inspection_ignores_policy_threshold_and_missing_fields() -> None:
    vin, fields = parse_inspection(
        "- 车辆识别代号 VIN：LSVAM2026E9000102\n"
        "- 动力电池 SOH 检测值：76.5%（需按 SOH < 80% 下浮 15%-25% 估值）"
    )
    assert vin == "LSVAM2026E9000102"
    assert str(fields.battery_soh) == "76.5"
    assert fields.mileage_km is None and fields.condition_grade is None


@pytest.mark.parametrize("extra", [
    "VIN：LSVAM2026E9000101", "另车 LSVAM2026E9000101", "里程：4.2万公里",
    "车况等级：E", "SOH：101%", "SOH：80%\nSOH：90%", "无数据",
])
def test_inspection_rejects_uncertain_values(extra: str) -> None:
    with pytest.raises(AppError, match="Check inspection fields"):
        parse_inspection("VIN：LSVAM2026E9000102\n" + extra)
