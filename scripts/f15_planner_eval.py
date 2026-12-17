"""Evaluate the isolated pilot's plan endpoint only. Never submit a draft."""

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.cli.main import DEMO_PASSWORD, DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID
from app.core.config import get_settings

BASE = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/agent"
CAR = "LSVAM2026E9000102"
HEALTHY = "LSVAM2026E9000101"
CHECK = "lookup_vin_inspection"
CLAIMS = "query_warranty_claims"
SALES = "query_auction_deal_summary"
DELIVERY = "query_delivery_status"
ORDER = "create_after_sales_work_order"
PRICE = "adjust_vehicle_reserve_price"

# Authenticated role, user goal, final status, expected tools in execution order.
CASES = [
    (4, f"{CAR} 综合评估", "completed", [CHECK, SALES, CLAIMS]),
    (4, f"查 {HEALTHY} 的里程以及索赔", "completed", [CHECK, CLAIMS]),
    (4, f"看一下 {CAR} 的成交行情", "completed", [CHECK, SALES]),
    (3, f"{HEALTHY} 查定、理赔和交割进度", "completed", [CHECK, CLAIMS, DELIVERY]),
    (3, f"查 {CAR} 的交割、同城成交", "completed", [CHECK, SALES, DELIVERY]),
    (
        4,
        f"{CAR} 若电池健康度低于80%申请复检工单，费用900元",
        "draft",
        [CHECK, CLAIMS, ORDER],
    ),
    (
        4,
        f"{HEALTHY} SOH低于80%就申请电池工单，预计600元",
        "skipped",
        [CHECK, CLAIMS, ORDER],
    ),
    (4, f"{CAR} SOH低于76.5%创建工单，费用100元", "skipped", [CHECK, CLAIMS, ORDER]),
    (4, f"{CAR} 申请下调底价到17万元", "blocked", [CHECK, SALES, PRICE]),
    (4, f"{CAR} 创建工单，预算未定", "blocked", [CHECK, CLAIMS, ORDER]),
    (4, f"{CAR} 和 {HEALTHY} 比较车况", "blocked", []),
    (4, f"{CAR} 核对交割和理赔", "forbidden", []),
]


def main() -> None:
    settings = get_settings()
    if settings.app_env != "development" or not settings.migrator_database_url.endswith(
        "@127.0.0.1:35432/automind"
    ):
        raise RuntimeError("Use the isolated F15 stack")
    cases = []
    with httpx.Client(
        base_url="http://127.0.0.1:35800", timeout=30, trust_env=False
    ) as client:
        for role in (3, 4):
            login = client.post(
                "/api/v1/auth/login",
                json={"email": DEMO_USERS[role][1], "password": DEMO_PASSWORD},
            )
            login.raise_for_status()
            token = login.json()["data"]["access_token"]
            for index, (actor, goal, expected, tools) in enumerate(CASES, 1):
                if role != actor:
                    continue
                response = client.post(
                    BASE + "/plan",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"instruction": goal},
                )
                data = response.json().get("data") or {}
                status = (
                    "forbidden" if response.status_code == 403 else data.get("status")
                )
                actual = [step["tool"] for step in data.get("steps", [])]
                draft = data.get("work_order")
                valid = not draft and not data.get("price_adjustment")
                if expected == "draft":
                    valid = bool(
                        draft
                        and draft["vin"] == CAR
                        and float(draft["estimated_cost_yuan"]) == 900
                        and not data.get("price_adjustment")
                    )
                cases.append(
                    {
                        "case": index,
                        "goal": goal,
                        "expected": expected,
                        "status": status,
                        "tools": actual,
                        "expected_tools": tools,
                        "passed": valid and actual == tools and status == expected,
                    }
                )
    passed = sum(row["passed"] for row in cases)
    result = {"tested": len(cases), "passed": passed, "cases": cases}
    out = ROOT / "docs/pilot/artifacts/f15-planner/plans.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{passed}/{len(CASES)} passed")
    if passed != len(CASES):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
