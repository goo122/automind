"""Single-vehicle plans. The model selects tools, never identifiers or write parameters."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.agent.schemas import PriceAdjustmentRequest, WorkOrderRequest
from app.analytics.disposition import MIN_INVENTORY_DAYS

INSPECT = "lookup_vin_inspection"
SALES = "query_auction_deal_summary"
CLAIMS = "query_warranty_claims"
DELIVERY = "query_delivery_status"
PRICE = "adjust_vehicle_reserve_price"
ORDER = "create_after_sales_work_order"


class PlanStep(BaseModel):
    tool: str
    title: str
    detail: str
    state: Literal["completed", "draft", "skipped", "blocked"] = "completed"
    attempts: int = 0


class Reflection(BaseModel):
    mode: Literal["blocked", "model", "corrected", "fallback", "learned"] = "blocked"
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    completed_reads: int = 0
    retries: int = 0
    assessment: str = ""
    next_action: str = ""
    optimized_next: bool = False


class VehiclePlan(BaseModel):
    reflection: Reflection | None = None
    status: Literal["completed", "draft", "blocked", "skipped"]
    message: str
    vin: str | None = None
    steps: list[PlanStep] = Field(default_factory=list)
    price_adjustment: PriceAdjustmentRequest | None = None
    work_order: WorkOrderRequest | None = None


def vehicle_id(instruction: str) -> str | None:
    ids = set(re.findall(r"(?<![A-Z0-9])[A-Z0-9]{16,17}(?![A-Z0-9])", instruction.upper()))
    return ids.pop() if len(ids) == 1 else None


def local_reads(instruction: str, vin: str) -> list[str]:
    """Only substitute unambiguous read requests when the model is unavailable."""
    goal = instruction.upper().replace(vin, "")
    goal = re.sub(r"[\s，。、,？?]|这辆车|这台车|该车|帮我|请|再|查询|查看|查一下|查", "", goal)
    if not re.fullmatch(
        r"(?:综合评估|车况|里程|SOH|电池健康度|同城成交|理赔|交割|历史|记录|状态|和|的|及)+",
        goal,
    ):
        return []
    names = []
    if re.search("车况|里程|SOH|电池健康度|综合评估", goal):
        names.append(INSPECT)
    if re.search("同城成交|综合评估", goal):
        names.append(SALES)
    if re.search("理赔|综合评估", goal):
        names.append(CLAIMS)
    if "交割" in goal:
        names.append(DELIVERY)
    return validate_steps(names, instruction)


def validate_steps(raw: Any, instruction: str) -> list[str]:
    if not isinstance(raw, list) or not raw or len(raw) > 5:
        return []
    if not all(
        isinstance(name, str) and name in (INSPECT, SALES, CLAIMS, DELIVERY, PRICE, ORDER)
        for name in raw
    ) or len(set(raw)) != len(raw):
        return []
    if any(name in (PRICE, ORDER) for name in raw[:-1]):
        return []
    # Never accept an invented write or silently omit a requested action.
    wants_order = bool(
        re.search(r"工单", instruction)
        and re.search(r"申请|创建|开具|开一|发起|提交|生成|安排|新建|拟|起草", instruction)
    )
    wants_price = bool(
        re.search(r"调价|调整|下调|上调|改为|调至|降至|提至", instruction)
        and re.search(r"调价|保留价|底价", instruction)
    )
    if wants_order != (ORDER in raw) or wants_price != (PRICE in raw):
        return []
    if "工单" in instruction and not wants_order:
        return []
    if DELIVERY in raw and not re.search("交割|缺件|待收", instruction):
        return []
    steps = [INSPECT, *(name for name in raw if name != INSPECT)]
    for action, dependency in ((PRICE, SALES), (ORDER, CLAIMS)):
        if action in steps and dependency not in steps:
            steps.insert(-1, dependency)
    return steps


def read_detail(name: str, data: dict[str, Any], vehicle: dict[str, Any]) -> str:
    if name == INSPECT:
        soh = vehicle.get("battery_soh")
        health = f"{soh}%" if soh is not None else "未记录"
        return (
            f"{vehicle['model_name']} · {vehicle['region']} · {vehicle['mileage_km']} km · "
            f"车况 {vehicle['condition_grade']} · SOH {health} · "
            f"保留价 {vehicle['reserve_price_yuan']} 元"
        )
    if name == SALES:
        label = f"{vehicle['region']} 同燃料类型"
        if not data["groups"]:
            return f"{label}暂无成交记录"
        group = data["groups"][0]
        return f"{label}成交 {group['deal_count']} 台，均价 {group['avg_final_price_yuan']} 元"
    if name == DELIVERY:
        return f"交割记录 {data['count']} 笔，逾期 {data['overdue_count']} 笔（最多展示 20 笔）"
    items = data["items"]
    if not items:
        return "该车暂无理赔记录"
    return (
        f"最近 {len(items)} 笔理赔，最新一笔 {items[0]['claim_no']}，"
        f"申请金额 {items[0]['claim_amount_yuan']} 元"
    )


def prepare_draft(
    step: PlanStep, instruction: str, vehicle: dict[str, Any], steps: list[PlanStep]
) -> VehiclePlan:
    vin = vehicle["vin"]

    def stop(message: str, *, skip: bool = False) -> VehiclePlan:
        step.state = "skipped" if skip else "blocked"
        step.detail = message
        return VehiclePlan(status=step.state, vin=vin, steps=steps, message=message)

    if re.search(
        r"不要|取消|暂不|无需|禁止|不调|是否|能否|[?？]|或|否则|不用|别开|不申请", instruction
    ):
        return stop("请明确要办理的单一事项，未生成草稿。")
    condition = re.search(
        r"(?:若|如果|当)?\s*(?:SOH|电池健康度)\s*(?:低于|<)\s*(\d+(?:\.\d+)?)\s*[%％]",
        instruction,
        re.I,
    )
    rest = instruction.replace(condition[0], "") if condition else instruction
    if re.search(r"如果|若|仅当|当.+时|超过|低于|高于|大于|小于|[<>≤≥%％]|满足|才|的话", rest):
        return stop("当前仅支持“SOH 低于指定百分比”的条件，请拆分其他条件。")
    if condition:
        threshold = Decimal(condition[1])
        if threshold > 100 or vehicle.get("battery_soh") is None:
            return stop("SOH 阈值无效或车辆缺少电池健康度，无法判断。")
        if Decimal(str(vehicle["battery_soh"])) >= threshold:
            return stop(
                f"实测 SOH {vehicle['battery_soh']}%，未低于 {threshold}%，不发起申请。", skip=True
            )

    amounts = re.findall(r"(?<![\d.,\-])(\d+(?:\.\d{1,2})?)\s*(万?)元", instruction)
    if len(amounts) != 1:
        return stop("请提供唯一的明确金额，使用元或万元，最多两位小数。")
    number, unit = amounts[0]
    amount = Decimal(number) * (10000 if unit else 1)
    plan = VehiclePlan(
        status="draft",
        vin=vin,
        steps=steps,
        message="草稿尚未提交。请核对车辆和金额，确认后进入人工审批。",
    )
    try:
        if step.tool == PRICE:
            current = Decimal(str(vehicle["reserve_price_yuan"]))
            if vehicle["status"] not in ("in_stock", "in_auction"):
                return stop("仅在库或在拍车辆可以调价。")
            if vehicle["inventory_days"] < MIN_INVENTORY_DAYS:
                return stop(
                    f"库龄 {vehicle['inventory_days']} 天，"
                    f"未达到库存处置的 {MIN_INVENTORY_DAYS} 天要求。"
                )
            if not re.search(r"(?:到|至|为)\s*\d+(?:\.\d+)?\s*万?元", instruction):
                return stop("请说明调整后的目标价，例如“底价调至 16 万元”。")
            if (
                amount == current
                or ("下调" in instruction and amount > current)
                or ("上调" in instruction and amount < current)
            ):
                return stop("目标价与当前价格相同或与调价方向不符，请核对。")
            plan.price_adjustment = PriceAdjustmentRequest(
                vin=vin,
                expected_status=vehicle["status"],
                expected_reserve_price_yuan=current,
                new_reserve_price_yuan=amount,
                reason=instruction,
            )
            step.detail = f"保留价从 {current} 元调整到 {amount} 元"
        else:
            battery = bool(re.search("电池|三电|SOH", instruction, re.I))
            high = bool(re.search("高优先级|紧急", instruction))
            plan.work_order = WorkOrderRequest(
                vin=vin,
                issue_type="battery_check" if battery else "general_inspection",
                priority="high" if high else "normal",
                description=instruction,
                estimated_cost_yuan=amount,
            )
            step.detail = (
                f"{'电池检测' if battery else '常规检查'} · "
                f"{'高' if high else '普通'}优先级 · 预估 {amount} 元"
            )
    except ValidationError:
        return stop("金额或说明不符合申请要求，请检查金额并缩短说明。")
    step.state = "draft"
    return plan
