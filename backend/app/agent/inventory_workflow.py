"""Short-lived, owner-scoped inventory plans. No step can submit an approval."""

import asyncio
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.permissions import PERM_PROJECT_DISPOSITION_READ, PERM_PROJECT_KB_READ
from app.access.service import VerifiedContext
from app.agent.schemas import DispositionPolicyEvidence, ToolSpec
from app.analytics.disposition import (
    BEIJING,
    MIN_INVENTORY_DAYS,
    DispositionCandidates,
    DispositionEvidence,
    DispositionVehicle,
    VehicleVin,
    get_evidence,
    list_candidates,
)
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import compute_request_hash


def evidence_hash(evidence: DispositionEvidence) -> str:
    return compute_request_hash(evidence.model_dump(mode="json", exclude={"retrieved_at"}))


def tool(name: str, title: str, inputs: dict[str, str], output: str, *needs: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        title=title,
        description="库存任务 · " + title,
        risk_level="read",
        required_permission=(
            PERM_PROJECT_KB_READ if name == "pricing_policy" else PERM_PROJECT_DISPOSITION_READ
        ),
        parameters_hint=inputs,
        output_hint=output,
        depends_on=list(needs),
    )


INVENTORY_TOOLS = (
    tool(
        "inventory_filter",
        "筛选在库及在拍车辆",
        {"filters": "库龄、SOH、能源、VIN 或成交单号"},
        "车辆清单与数据批次",
    ),
    tool(
        "vehicle_sales",
        "核对流拍及可比成交",
        {"vin": "已选车辆"},
        "90 天拍卖历史及同类成交分布",
        "inventory_filter",
    ),
    tool(
        "pricing_policy",
        "查找有效定价制度",
        {"vehicle": "车型、能源及地区"},
        "当前发布版本和片段编号",
        "inventory_filter",
    ),
    tool(
        "risk_review",
        "核对证据与业务状态",
        {"evidence": "成交与制度"},
        "可用性、风险、待核实事项",
        "vehicle_sales",
        "pricing_policy",
    ),
    tool(
        "price_draft",
        "起草处置理由",
        {"review": "核对结果"},
        "只读建议草稿，不提交审批",
        "risk_review",
    ),
)


class InventoryInput(BaseModel):
    instruction: str = Field(min_length=2, max_length=500, pattern=r"\S")
    confirmed_vin: VehicleVin | None = None


class InventoryAdvance(BaseModel):
    revision: int = Field(ge=0)
    vin: VehicleVin | None = None


class Criteria(BaseModel):
    intent: Literal["查询", "分析", "办理"]
    minimum_days: int
    soh_below: Decimal | None
    fuel: str | None
    exact_vin: str | None
    deal_no: str | None
    region: str | None
    price: Decimal | None


class Step(BaseModel):
    tool: ToolSpec
    status: Literal["pending", "done", "failed"] = "pending"
    attempts: int = 0
    message: str = ""


class InventoryRun(BaseModel):
    id: UUID
    revision: int = 0
    expires_at: datetime
    criteria: Criteria
    steps: list[Step]
    candidates: DispositionCandidates | None = None
    selected: DispositionVehicle | None = None
    evidence: DispositionEvidence | None = None
    policies: list[DispositionPolicyEvidence] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    draft: str = ""
    evidence_hash: str | None = None
    question: str = ""
    status: Literal["running", "choose", "failed", "complete", "stale"] = "running"


def clarify(message: str) -> AppError:
    return AppError(status_code=422, code="INVENTORY_CLARIFY", message=message)


def parse_inventory(body: InventoryInput) -> Criteria:
    q = re.sub(r"\s+", "", body.instruction).upper().replace("％", "%")
    if not re.search(
        r"库存|库龄|压库|在库|在拍|保留价|调价|SOH|电池健康|成交单|拍卖单|订单号|车架号|VIN|这辆|该车",
        q,
    ):
        raise clarify("请说明库存筛选条件，或提供 VIN、拍卖成交单号。")
    intent: Literal["查询", "分析", "办理"] = "查询"
    if re.search("建议|分析|核对|评估|风险|结合|对比|可比|流拍|制度|处置", q):
        intent = "分析"
    if re.search("办理|申请|提交|调价|草稿|调至|调整到|调整为", q):
        intent = "办理"
    age_query = re.sub(r"最?近90天", "", q)
    days = re.findall(
        r"(不低于|不少于|大于等于|超过|大于|高于|满|>=|≥|>)?(\d+)天(以上|及以上)?", age_query
    )
    if len(days) > 1 or re.search(
        r"(?<!不)(少于|低于|小于|不超过|不足|<=|<|≤)\d+天|\d+天(内|以下)", q
    ):
        raise clarify("请使用一个库龄下限，例如“满30天”或“超过30天”。")
    minimum = MIN_INVENTORY_DAYS
    if days:
        op, number, _ = days[0]
        minimum = int(number) + int(op in ("超过", "大于", "高于", ">"))
        if minimum > 36500:
            raise clarify("请核对库龄天数。")
    soh = None
    if re.search("SOH|电池健康|%", q):
        matches = re.findall(r"(?<!不)(?:低于|不足|小于|<)(\d+(?:\.\d+)?)(?![\d.天])", q)
        if len(matches) != 1:
            raise clarify("电池健康度按严格小于筛选，请写明如“SOH低于85%”。")
        soh = Decimal(matches[0])
        if not 0 < soh <= 100:
            raise clarify("请填写大于 0 且不超过 100 的 SOH 百分数。")
    fuel = (
        "phev"
        if "插混" in q
        else "ev"
        if "纯电" in q
        else "ice"
        if "燃油" in q
        else "new"
        if "新能源" in q or soh is not None
        else None
    )
    if fuel == "ice" and soh is not None:
        raise clarify("燃油车没有电池健康度记录，请改选新能源车或移除 SOH。")
    deals = re.findall(r"(?:成交单|拍卖单|订单)(?:号)?[:：]?([A-Z0-9-]+)", q)
    explicit = re.findall(r"(?:VIN|车架号)[:：]?([A-Z0-9-]+)", q)
    if not explicit and not deals:
        explicit = re.findall(r"(?<![A-Z0-9])([A-Z0-9]{17})(?![A-Z0-9])", q)
    if len(set(explicit)) > 1 or len(set(deals)) > 1:
        raise clarify("请一次指定一辆车或一个成交单号。")
    if explicit and body.confirmed_vin and explicit[0] != body.confirmed_vin:
        raise clarify("问题中的 VIN 与当前限定车辆不一致，请核实或取消限定。")
    vin = explicit[0] if explicit else body.confirmed_vin
    if not vin and not deals and re.search("这辆|该车|这台|上次|VIN|车架号|订单号|成交单号", q):
        raise clarify("请先选定车辆，或在问题中补充完整 VIN 或成交单号。")
    if not vin and not deals and intent == "办理" and not days and not soh and "库存" not in q:
        raise clarify("要为哪辆车调价？请补充 VIN 或库存筛选条件。")
    region = re.search(r"(?:地区|城市)[:：]([^，,。；;]+)", q)
    price_match = re.search(
        r"(?:调价至|调价到|调至|调整为|调整到|调到|改为)(\d+(?:\.\d+)?)(万?)", q
    )
    price = None
    if price_match:
        price = Decimal(price_match[1]) * (10000 if price_match[2] else 1)
        if price <= 0 or price >= 10**10 or price != price.quantize(Decimal("0.01")):
            raise clarify("请核对目标保留价，金额以元为单位，最多两位小数。")
    return Criteria(
        intent=intent,
        minimum_days=minimum,
        soh_below=soh,
        fuel=fuel,
        exact_vin=vin,
        deal_no=deals[0] if deals else None,
        region=region[1] if region else None,
        price=price,
    )


async def pricing_policy(
    session: AsyncSession, vehicle: DispositionVehicle
) -> list[DispositionPolicyEvidence]:
    rows = await session.execute(
        text("""
        SELECT d.id AS document_id, dv.id AS version_id, c.id AS chunk_id,
               dv.display_name,dv.version_no
        FROM public.documents d
        JOIN public.knowledge_bases k ON k.id=d.kb_id AND k.status='active'
        JOIN public.document_versions dv ON dv.id=d.published_version_id
        JOIN public.document_chunks c ON c.version_id=dv.id AND c.document_id=d.id
            AND c.generation_id=k.active_generation_id
        JOIN public.document_builds b ON b.id=c.build_id AND b.is_selected
        WHERE d.status='active' AND dv.status='published'
          AND (dv.effective_from IS NULL OR dv.effective_from<=now())
          AND (dv.effective_to IS NULL OR dv.effective_to>=now())
          AND (dv.category IN ('valuation','pricing','定价制度') OR 'pricing'=ANY(dv.tags))
          AND (NOT EXISTS (SELECT 1 FROM unnest(dv.tags) t WHERE t LIKE '车型:%')
            OR '车型:全车型'=ANY(dv.tags) OR :model=ANY(dv.tags))
          AND (NOT EXISTS (SELECT 1 FROM unnest(dv.tags) t WHERE t LIKE '地区:%')
            OR '地区:全国'=ANY(dv.tags) OR :region=ANY(dv.tags))
          AND c.content ~ '调价|保留价|估值|核价|定价|SOH'
          AND length(trim(c.content))>20
        ORDER BY (c.content ~ 'SOH|电池健康' AND :electric) DESC,
                 dv.effective_from DESC NULLS LAST,d.id,c.chunk_index LIMIT 4
    """),
        {
            "model": "车型:" + vehicle.model_name,
            "region": "地区:" + vehicle.region,
            "electric": vehicle.fuel_type in ("ev", "phev"),
        },
    )
    return [DispositionPolicyEvidence(**r) for r in rows.mappings()]


def check_evidence(run: InventoryRun) -> None:
    evidence = run.evidence
    assert evidence and run.selected and run.candidates
    v = evidence.vehicle
    if v != run.selected or evidence.coverage != run.candidates.coverage:
        run.status = "stale"
        run.question = "车辆、流拍记录或数据批次已变化，请重新筛选。"
        return
    run.evidence_hash = evidence_hash(evidence)
    run.checks = []
    if not evidence.coverage.inventory_current:
        run.checks.append("库存快照非当日或尚未确认，请先登记数据批次。")
    if not evidence.coverage.deals_complete:
        run.checks.append("近 90 天成交覆盖未确认，不能把缺失记录当成零流拍。")
    elif evidence.comparables.median_yuan is None:
        run.checks.append("同区域同车型可比成交不足 5 笔，请补充独立定价依据。")
    if v.inventory_days < MIN_INVENTORY_DAYS:
        run.checks.append("未满 30 天，不满足库存处置调价条件。")
    if v.battery_soh is not None and v.battery_soh < 85:
        run.checks.append("电池健康度偏低，请先核对三电检测及披露记录。")
    run.checks.append(
        "请人工核实候选条款的适用范围和例外情形。"
        if run.policies
        else "未找到当前有效的定价制度，请向资料管理员核实。"
    )


def draft_reason(evidence: DispositionEvidence) -> str:
    v = evidence.vehicle
    facts = [f"库龄 {v.inventory_days} 天"]
    if v.battery_soh is not None:
        facts.append(f"电池 SOH {v.battery_soh}%")
    if v.unsold_count is not None:
        facts.append(f"近 90 天流拍 {v.unsold_count} 次")
    sales = evidence.comparables
    if sales.median_yuan is not None:
        facts.append(f"同区域同车型有效成交 {sales.count} 笔，中位价 {sales.median_yuan} 元")
    advice = (
        "建议先复核电池检测记录，再核定保留价。"
        if v.battery_soh is not None and v.battery_soh < 85
        else "建议结合车况复核保留价。"
    )
    if sales.median_yuan is None:
        advice += "可比依据不足，需补充独立报价。"
    if not evidence.can_submit:
        advice += "当前仅供核查，暂不能提交调价。"
    return "，".join(facts) + "。" + advice


class InventoryWorkflow:
    def __init__(self, factory: async_sessionmaker[AsyncSession], ctx: VerifiedContext):
        self.factory = factory
        self.ctx = ctx

    def scoped(self) -> ScopedUnitOfWork:
        return ScopedUnitOfWork(
            self.factory,
            user_id=self.ctx.user_id,
            tenant_id=self.ctx.tenant_id,
            project_id=self.ctx.project_id,
        )

    def authorize(self, steps: list[Step]) -> None:
        if any(s.tool.required_permission not in self.ctx.permissions for s in steps):
            raise AppError(
                status_code=403, code="ACTION_FORBIDDEN", message="缺少任务所需的业务权限"
            )

    async def start(self, body: InventoryInput) -> InventoryRun:
        criteria = parse_inventory(body)
        tools = INVENTORY_TOOLS[:1] if criteria.intent == "查询" else INVENTORY_TOOLS
        run = InventoryRun(
            id=uuid4(),
            criteria=criteria,
            expires_at=datetime.now(BEIJING) + timedelta(minutes=15),
            steps=[Step(tool=t) for t in tools],
        )
        self.authorize(run.steps)
        async with self.scoped() as uow:
            await uow.session.execute(
                text("DELETE FROM public.inventory_runs WHERE expires_at<=now()")
            )
            await uow.session.execute(
                text("""
                INSERT INTO public.inventory_runs(id,tenant_id,project_id,owner_id,expires_at,state)
                VALUES(:id,:tid,:pid,:uid,:expires,CAST(:state AS jsonb))
            """),
                {
                    "id": run.id,
                    "tid": self.ctx.tenant_id,
                    "pid": self.ctx.project_id,
                    "uid": self.ctx.user_id,
                    "expires": run.expires_at,
                    "state": run.model_dump_json(),
                },
            )
        return run

    async def load(self, task: UUID, body: InventoryAdvance | None = None) -> InventoryRun:
        async with self.scoped() as uow:
            value = await uow.session.scalar(
                text(
                    "SELECT state FROM public.inventory_runs WHERE id=:id AND expires_at>now()"
                    + (" FOR UPDATE" if body else "")
                ),
                {"id": task},
            )
            if not value:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="任务已过期或不存在，请重新开始",
                )
            run = InventoryRun.model_validate(value)
            self.authorize(run.steps)
            if run.selected and any(
                s.tool.name == "pricing_policy" and s.status == "done" for s in run.steps
            ):
                current = await pricing_policy(uow.session, run.selected)
                if current != run.policies:
                    raise AppError(
                        status_code=409,
                        code="SOURCE_CHANGED",
                        message="定价制度或可见范围已变化，请重新开始库存任务。",
                    )
            if not body or run.revision != body.revision or run.status in ("complete", "stale"):
                return run
            if run.status == "choose":
                assert run.candidates
                hits = [v for v in run.candidates.items if v.vin.upper() == body.vin]
                if len(hits) != 1:
                    raise clarify("请从当前候选清单中明确选择一辆车。")
                run.selected = hits[0]
                run.question = ""
            elif body.vin:
                raise clarify("当前步骤不接受更换车辆，请重新筛选。")
            run.status = "running"
            done = {s.tool.name for s in run.steps if s.status == "done"}
            ready = [s for s in run.steps if s.status != "done" and set(s.tool.depends_on) <= done]
            for step in ready:
                await self.execute(run, step, session=uow.session)
            if any(s.status == "failed" for s in ready):
                run.status = "failed"
            elif run.status == "running" and all(s.status == "done" for s in run.steps):
                run.status = "complete"
            run.revision += 1
            await uow.session.execute(
                text("""
                UPDATE public.inventory_runs SET state=CAST(:state AS jsonb) WHERE id=:id
            """),
                {"id": task, "state": run.model_dump_json()},
            )
            return run

    async def execute(
        self, run: InventoryRun, step: Step, *, session: AsyncSession | None = None
    ) -> None:
        for attempt in range(2):
            step.attempts += 1
            try:
                async with asyncio.timeout(8):
                    step.message = await self.perform(run, step.tool.name, session=session)
                step.status = "done"
                return
            except (TimeoutError, OperationalError):
                step.message = "读取超时或服务暂不可用，请重试。"
                if attempt == 0:
                    await asyncio.sleep(0.15)
            except AppError as exc:
                if exc.status_code == 403:
                    raise
                step.message = "车辆不可用或标识不唯一，请重新核实库存。"
                break
        step.status = "failed"

    async def perform(
        self, run: InventoryRun, name: str, *, session: AsyncSession | None = None
    ) -> str:
        if name == "risk_review":
            check_evidence(run)
            return run.question or f"已核对批次、业务状态及制度，{len(run.checks)} 项待确认"
        if name == "price_draft":
            assert run.evidence
            run.draft = draft_reason(run.evidence)
            return "已生成处置草稿，未提交审批"
        if session is not None:
            return await self._perform_with_session(run, name, session)
        async with self.scoped() as uow:
            return await self._perform_with_session(run, name, uow.session)

    async def _perform_with_session(
        self, run: InventoryRun, name: str, session: AsyncSession
    ) -> str:
        if name == "inventory_filter":
            c = run.criteria
            candidates = await list_candidates(
                session,
                region=c.region,
                status=None,
                search=None,
                offset=0,
                limit=50,
                minimum_days=c.minimum_days,
                soh_below=c.soh_below,
                fuel=c.fuel,
                exact_vin=c.exact_vin,
                deal_no=c.deal_no,
            )
            run.candidates = candidates
            count = len(candidates.items)
            if not count:
                run.status = "complete"
                run.steps = run.steps[:1]
                run.question = "暂无匹配车辆，请核对 VIN、库龄和 SOH 条件后重新筛选。"
            elif c.intent != "查询":
                if count == 1:
                    run.selected = candidates.items[0]
                else:
                    run.status = "choose"
                    run.question = "有多辆车符合条件，请选择本次核对的 VIN。"
            return f"返回 {count} 辆" + (
                "，仅列前 50 辆，请缩小范围" if candidates.has_more else ""
            )
        assert run.selected
        if name == "vehicle_sales":
            e = await get_evidence(session, run.selected.vin.upper())
            run.evidence = e
            return f"近 90 天可比成交 {e.comparables.count} 笔"
        if name == "pricing_policy":
            run.policies = await pricing_policy(session, run.selected)
            return f"找到 {len(run.policies)} 条有效定价参考"
        raise ValueError(name)
