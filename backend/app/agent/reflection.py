"""Review bounded tool decisions and use only verified corrections for future reads."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext
from app.agent.planner import Reflection, VehiclePlan


def review(plan: VehiclePlan, trace: Reflection) -> None:
    trace.completed_reads = sum(s.state == "completed" for s in plan.steps)
    trace.retries = sum(max(0, s.attempts - 1) for s in plan.steps)
    failed = [s.title for s in plan.steps if s.attempts and s.state != "completed"]
    if plan.status == "draft":
        trace.assessment = "已完成前置查询并生成草稿，尚未执行申请。"
        trace.next_action = "核对车辆、金额和办理依据后再决定是否提交审批。"
    elif plan.status == "skipped":
        trace.assessment = "条件核验未通过，已按要求跳过申请。"
        trace.next_action = "保留当前结果，条件变化后重新核验。"
    elif plan.status == "blocked":
        trace.assessment = "未完成查询：" + "、".join(failed) if failed else plan.message
        trace.next_action = (
            "先恢复缺失的查询，再核对办理条件。" if failed else "请根据上方提示补充依据后重新规划。"
        )
    else:
        trace.assessment = (
            "计划内查询均已完成。" if not trace.retries else "重试后已完成计划内查询。"
        )
        trace.next_action = "如需办理，请另行明确申请事项。"
    plan.reflection = trace


async def prefer_local(session: AsyncSession, profile: UUID, intent: str) -> bool:
    return bool(
        await session.scalar(
            text("""
        SELECT 1 FROM public.agent_read_feedback
        WHERE intent=:intent AND profile=:profile AND streak=2
          AND updated_at > now() - interval '10 minutes'
    """),
            dict(intent=intent, profile=str(profile)),
        )
    )


async def record(
    session: AsyncSession,
    ctx: VerifiedContext,
    profile: UUID,
    intent: str,
    plan: VehiclePlan,
    trace: Reflection,
) -> None:
    # A successful shortcut must not extend its own lifetime.
    if trace.mode == "learned" and plan.status == "completed":
        trace.optimized_next = True
        return
    corrected = trace.mode in ("corrected", "fallback") and plan.status == "completed"
    streak = await session.scalar(
        text("""
        INSERT INTO public.agent_read_feedback AS f
            (tenant_id,project_id,user_id,intent,profile,streak)
        VALUES (:tid,:pid,:uid,:intent,:profile,:value)
        ON CONFLICT (tenant_id,project_id,user_id,intent) DO UPDATE SET
            profile=excluded.profile, updated_at=now(),
            streak=CASE WHEN excluded.streak=0 THEN 0
                WHEN f.profile=excluded.profile AND f.updated_at>now()-interval '10 minutes'
                THEN least(2,f.streak+1) ELSE 1 END
        RETURNING streak
    """),
        dict(
            tid=ctx.tenant_id,
            pid=ctx.project_id,
            uid=ctx.user_id,
            profile=str(profile),
            intent=intent,
            value=int(corrected),
        ),
    )
    trace.optimized_next = streak == 2
