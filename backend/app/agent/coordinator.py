"""Bounded cross-module planning. Only dashboard reads happen during planning."""

import re
from datetime import date, datetime, timedelta
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import permissions as perm
from app.agent.planner import vehicle_id
from app.analytics.dashboard import BoardPeriod, BoardRow, Dashboard, dashboard
from app.analytics.disposition import BEIJING
from app.analytics.reports import DAY, TITLES, Kind, period
from app.core.errors import AppError
from app.qa.prompt_guard import contains_prompt_injection_attack


class ReportProposal(BaseModel):
    kind: Kind
    end: date


class BusinessStep(BaseModel):
    module: Literal["sales", "diagnosis", "inventory", "vehicle", "report", "clarify"]
    detail: str
    instruction: str | None = None
    from_inventory: bool = False
    proposal: ReportProposal | None = None


class BusinessPlan(BaseModel):
    steps: list[BusinessStep]


def compare_sales(board: Dashboard, steps: list[BusinessStep]) -> bool:
    def rows(window: BoardPeriod) -> list[BoardRow]:
        return [r for r in board.sales or [] if r.day and window.start <= r.day <= window.end]

    def rate(items: list[BoardRow]) -> Fraction:
        return Fraction(sum(r.status == "completed" for r in items), len(items))

    def describe(window: BoardPeriod, items: list[BoardRow]) -> str:
        label = f"{window.start} 至 {window.end}"
        if not items:
            return f"{label} 无样本"
        won = sum(r.status == "completed" for r in items)
        return f"{label} 成交 {won}/{len(items)} 单（{float(rate(items)):.2%}）"

    current, previous = rows(board.current), rows(board.previous)
    steps.append(
        BusinessStep(
            module="sales",
            detail=(
                f"{describe(board.current, current)}，"
                f"前一等长周期 {describe(board.previous, previous)}。"
                f"数据批次 {board.batch or '待确认'}。"
            ),
        )
    )
    if not (board.current.confirmed and board.previous.confirmed and current and previous):
        detail = "两期覆盖未确认或缺少样本，暂停归因和自动追加排查。请先核对成交批次。"
    elif rate(current) >= rate(previous):
        detail = "成交率未下降，跳过下降归因。"
    else:

        def by_city(items: list[BoardRow]) -> dict[str, list[BoardRow]]:
            groups: dict[str, list[BoardRow]] = {}
            for item in items:
                groups.setdefault(item.city, []).append(item)
            return groups

        changes = []
        earlier = by_city(previous)
        for city, now in by_city(current).items():
            before = earlier.get(city)
            if before and rate(now) < rate(before):
                changes.append((rate(before) - rate(now), city, len(now), len(before)))
        clues = "、".join(
            f"{city or '未知地区'} 下降 {float(delta) * 100:.2f} 个百分点"
            f"（本期 {n} 单，上期 {m} 单）"
            for delta, city, n, m in sorted(changes, reverse=True)[:3]
        )
        detail = (
            "成交率下降。"
            + (clues or "暂无同城下降样本，请核对成交结构变化")
            + "。仅作为排查线索，不能据此认定原因。"
        )
        steps.append(BusinessStep(module="diagnosis", detail=detail))
        return True
    steps.append(BusinessStep(module="diagnosis", detail=detail))
    return False


def report_step(goal: str, today: date, permissions: frozenset[str]) -> BusinessStep:
    if perm.PERM_PROJECT_MEMBER_MANAGE_REGULAR not in permissions:
        return BusinessStep(module="report", detail="只有业务线管理员可生成报告，请联系管理员。")
    kinds: dict[str, Kind] = {
        "日报": "daily",
        "周报": "weekly",
        "月报": "monthly",
        "库存专题": "stock",
        "售后专题": "service",
        "交割专题": "delivery",
        "质保专题": "claims",
        "新能源专题": "ev",
    }
    choices = {v for k, v in kinds.items() if k in goal}
    if len(choices) > 1 or re.search("本月月报|本周周报|今[天日]日报", goal):
        return BusinessStep(module="report", detail="请指定一个已结束的报告周期。")
    kind: Kind = next(iter(choices), "weekly")
    end = today - DAY
    if kind == "weekly":
        end = today - timedelta(days=today.weekday() + 1)
    if kind == "monthly":
        end = today.replace(day=1) - DAY
    start, _ = period(kind, end)
    return BusinessStep(
        module="report",
        detail=f"{TITLES[kind]} · {start} 至 {end}。按最近完整周期独立取数，生成后仍需审核。",
        proposal=ReportProposal(kind=kind, end=end),
    )


async def coordinate(session: AsyncSession, permissions: frozenset[str], goal: str) -> BusinessPlan:
    steps: list[BusinessStep] = []
    today = datetime.now(BEIJING).date()
    if contains_prompt_injection_attack(goal) or not 2 <= len(goal.strip()) <= 300:
        return BusinessPlan(
            steps=[BusinessStep(module="clarify", detail="请提供 2 至 300 字的具体业务目标。")]
        )
    sales = re.search("经营情况|经营分析|经营表现|成交率|成交量|经营数据", goal)
    business = re.sub(r"(库存|交割|质保|新能源|售后)专题(?:报告)?", "", goal)
    stock = re.search("库存|积压|库龄|压库|在库|在拍|处置", business)
    vin = vehicle_id(goal)
    decline = False
    if sales:
        if perm.PERM_PROJECT_META_READ not in permissions:
            steps.append(BusinessStep(module="sales", detail="缺少驾驶舱查看权限。"))
        elif re.search(r"上月|去年|今年|季度|上周|本周|\d+月|\d{4}[-年]|近(?!30天)\d+天", goal):
            steps.append(
                BusinessStep(module="sales", detail="经营分析支持本月或近30天，请调整周期。")
            )
        else:
            start = today.replace(day=1) if "本月" in goal else today - timedelta(days=29)
            try:
                board = await dashboard(
                    session, frozenset({perm.PERM_PROJECT_QA_QUERY}), start, today
                )
                decline = compare_sales(board, steps)
            except (TimeoutError, DBAPIError) as exc:
                if (
                    isinstance(exc, DBAPIError)
                    and not isinstance(exc, OperationalError)
                    and getattr(exc.orig, "sqlstate", None) != "57014"
                ):
                    raise
                # No more DB operations in this read-only plan after a failed snapshot.
                await session.rollback()
                steps.append(
                    BusinessStep(
                        module="sales",
                        detail="经营数据暂不可用，暂停归因，仅保留不依赖成交结果的任务。",
                    )
                )
            except AppError as exc:
                if exc.code != "BOARD_TOO_LARGE":
                    raise
                steps.append(
                    BusinessStep(module="sales", detail="明细超过上限，请在驾驶舱缩短查询周期。")
                )
    condition = re.search(r"(?:若|如果|当(?!前)|假如|如)[^，。；,]{0,10}成交率([^，。；,]*)", goal)
    if condition and not re.fullmatch(
        r"(?:环比)?(?:下降|降低|下滑)(?:时|了)?", condition[1].strip()
    ):
        steps.append(
            BusinessStep(module="clarify", detail="当前支持“若成交率下降，…”条件，请核对后再执行。")
        )
        return BusinessPlan(steps=steps)
    vehicle = re.search("工单|理赔|交割|质保|车况|检测|调价|底价|保留价|VIN|车架号", business, re.I)
    if condition and not decline:
        steps.append(
            BusinessStep(module="clarify", detail="未确认成交率下降，后续条件任务未执行。")
        )
        return BusinessPlan(steps=steps)
    automatic = decline and not stock and not vin and re.search("原因|归因|排查|诊断", goal)
    if stock or automatic:
        detail = (
            "成交率下降，追加满30天库存排查。"
            if automatic
            else "按条件筛选库存，选车后核对成交和定价制度。"
        )
        instruction: str | None = (
            "分析库存满30天的车辆" if automatic else "分析库存，" + re.sub(r"最?近30天", "", goal)
        )
        if not {perm.PERM_PROJECT_DISPOSITION_READ, perm.PERM_PROJECT_KB_READ} <= permissions:
            detail = "库存排查需要库存处置和知识库读取权限。"
            instruction = None
        steps.append(BusinessStep(module="inventory", detail=detail, instruction=instruction))
    if (
        stock
        and steps[-1].instruction
        and re.search("工单|理赔|索赔|交割|车况|检测|调价|底价|保留价", business)
    ):
        steps.append(
            BusinessStep(
                module="vehicle",
                detail="仅在库存核对完成后使用选定的 VIN，申请需另行确认。",
                instruction=goal,
                from_inventory=True,
            )
        )
    elif not stock and (vin or vehicle):
        steps.append(
            BusinessStep(
                module="vehicle",
                detail="按单车目标查询，申请需另行确认。" if vin else "请提供一辆车的完整 VIN。",
                instruction=goal if vin else None,
            )
        )
    if re.search("报告|日报|周报|月报|专题", goal):
        steps.append(report_step(goal, today, permissions))
    if not steps:
        steps.append(
            BusinessStep(
                module="clarify", detail="请说明要分析的成交率、库存条件、单车 VIN 或报告类型。"
            )
        )
    return BusinessPlan(steps=steps)
