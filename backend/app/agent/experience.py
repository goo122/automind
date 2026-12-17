"""Retrieve reviewed cases within the current project. Never replay a past action."""

from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.permissions import PERM_PROJECT_MEMBER_MANAGE_REGULAR
from app.access.service import VerifiedContext

METHODS = {
    "vehicle": {
        "comparables": "复核同城同类成交与流拍记录，再评估保留价",
        "inspection": "复检车况和电池健康度，再确定上拍安排",
    },
    "order": {
        "parts": "核实配件到货时间，协调维修排期",
        "diagnosis": "复核故障诊断与历史工单，安排复检",
    },
    "delivery": {
        "documents": "逐项核对交割材料，跟进缺件",
        "payment": "核对收款流水和交割节点，确认未结款项",
    },
    "claim": {
        "proof": "按质保条款核对凭证及维修记录，补齐缺件",
        "coverage": "复查保障范围、故障分类与申请时间",
    },
    "patrol:rate": {
        "mix": "按城市和车型拆分成交变化，核实车源结构",
        "reserve": "核对流拍车辆和可比成交，复查保留价",
    },
    "patrol:claims": {
        "large": "逐单复核大额理赔及凭证",
        "volume": "拆分报案量与单均金额，核查集中补录",
    },
}


def topic(key: str) -> str:
    return key if key.startswith("patrol:") else key.split(":")[0]


class Case(BaseModel):
    key: str
    version: int
    label: str
    finished: datetime
    rating: int | None
    method: str | None
    timely: bool


class Experience(BaseModel):
    topic: str
    method: str
    samples: int
    score: float
    timely: int
    references: list[Case]


class Memory(BaseModel):
    history: list[Case]
    recommendations: list[Experience]


async def recall(
    session: AsyncSession, ctx: VerifiedContext, kinds: set[str], now: datetime
) -> Memory:
    manager = PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions
    rows = await session.execute(
        text("""
        WITH cases AS (
            SELECT task_key AS key,revision AS version,label,finished,rating,method,
                finished < deadline AS timely, assignee,
                CASE WHEN task_key LIKE 'patrol:%' THEN task_key
                     ELSE split_part(task_key,':',1) END AS topic
            FROM public.agent_completions
            WHERE finished BETWEEN :since AND :now
              AND split_part(task_key,':',1) = ANY(CAST(:kinds AS text[]))
        ), ranked AS (
            SELECT *, count(*) OVER w AS samples, avg(rating) OVER w AS score,
                sum(timely::int) OVER w AS on_time,
                row_number() OVER (PARTITION BY topic,method
                                   ORDER BY finished DESC,key,version DESC) AS n
            FROM cases WHERE method IS NOT NULL AND rating IS NOT NULL
            WINDOW w AS (PARTITION BY topic,method)
        )
        SELECT key,version,label,finished,rating,method,timely,topic,samples,score,on_time,n
        FROM ranked WHERE n <= 3
        UNION ALL
        (SELECT key,version,label,finished,rating,method,timely,topic,0,0,0,0
         FROM cases WHERE assignee=:uid ORDER BY finished DESC,key,version DESC LIMIT 10)
        ORDER BY n,finished DESC,key,version DESC
    """),
        dict(since=now - timedelta(days=180), now=now, kinds=list(kinds), uid=ctx.user_id),
    )
    history = []
    matches: dict[tuple[str, str], Experience] = {}
    for row in rows.mappings():
        method = METHODS.get(row.topic, {}).get(row.method)
        case = Case.model_validate({**row, "method": method})
        if not row.n:
            history.append(case)
            continue
        if not method or row.samples < 2 or row.score < 4:
            continue
        key = (row.topic, row.method)
        if row.n == 1 and row.rating >= 4:
            matches[key] = Experience(
                topic=row.topic,
                method=method,
                samples=row.samples,
                score=round(float(row.score), 2),
                timely=row.on_time,
                references=[],
            )
        if manager and key in matches:
            matches[key].references.append(case)
    ordered = sorted(
        matches.values(), key=lambda e: (-e.score, -e.timely / e.samples, -e.samples, e.method)
    )
    return Memory(history=history, recommendations=ordered)
