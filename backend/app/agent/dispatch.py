"""Project-scoped routing. Source records own resolution, never the recipient."""

import json
from collections import Counter
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import permissions as p
from app.access.service import VerifiedContext
from app.agent.experience import METHODS, topic
from app.core.errors import AppError

if TYPE_CHECKING:
    from app.agent.inbox import Task


class DispatchAction(BaseModel):
    key: str
    version: int
    action: Literal["accept", "review", "rate"]
    rating: int | None = Field(default=None, ge=1, le=5)
    method: str | None = Field(default=None, max_length=32)


def timing(started: datetime, now: datetime, priority: int) -> tuple[datetime, int]:
    duration = timedelta(hours={1: 4, 2: 8, 3: 24}[priority])
    deadline = started + duration
    return deadline, 2 if now >= deadline else int(now >= started + duration * 0.75)


GOAL_RULES = {
    "rate_goal": ("analyst", p.PERM_PROJECT_QA_QUERY),
    "delivery_goal": ("operator", p.PERM_PROJECT_DELIVERY),
    "claim_goal": ("project_admin", p.PERM_PROJECT_CLAIM_REVIEW),
    "goal": ("analyst", p.PERM_PROJECT_DISPOSITION_READ),
}

RULES = {
    **GOAL_RULES,
    "vehicle": ("analyst", p.PERM_PROJECT_DISPOSITION_READ),
    "order": ("operator", p.PERM_PROJECT_AGENT_WORK_ORDER_CREATE),
    "delivery": ("operator", p.PERM_PROJECT_DELIVERY),
    "claim": ("project_admin", p.PERM_PROJECT_CLAIM_REVIEW),
    "patrol": ("analyst", p.PERM_PROJECT_QA_QUERY),
}


def match_goals(choices: dict[str, list[UUID]], occupied: dict[UUID, str]) -> dict[UUID, str]:
    """Extend the current assignment without dropping any previously covered goal."""
    plan = occupied.copy()

    def place(key: str, seen: set[UUID]) -> bool:
        # Try all free members before moving an unaccepted assignment.
        for uid in sorted(choices.get(key, []), key=plan.__contains__):
            if uid in seen:
                continue
            seen.add(uid)
            if uid not in plan or place(plan[uid], seen):
                plan[uid] = key
                return True
        return False

    for key in choices:
        if key not in plan.values():
            place(key, set())
    return plan


async def dispatch(
    session: AsyncSession,
    ctx: VerifiedContext,
    sources: dict[str, "Task | None"],
    action: DispatchAction | None,
    now: datetime,
) -> None:
    params = {"tid": ctx.tenant_id, "pid": ctx.project_id}
    members = {
        r.uid: r for r in await session.execute(text("SELECT * FROM public.app_dispatch_members()"))
    }
    rows = {
        r.task_key: r
        for r in await session.execute(
            text("""
        SELECT task_key,assignee,state,revision,started,priority,level,position
        FROM public.agent_assignments WHERE state <> 'done'
    """)
        )
    }
    pinned: dict[str, UUID] = {}
    if p.PERM_PROJECT_DELIVERY in ctx.permissions:
        pinned = dict(
            (
                await session.execute(
                    text("""
            SELECT 'delivery:' || deal_id::text,owner_id FROM public.delivery_records
            WHERE owner_id IS NOT NULL AND finished_at IS NULL
        """)
                )
            ).all()
        )
    loads = Counter(r.assignee for key, r in rows.items() if key not in sources or sources[key])
    changes = []
    handled = False
    if action and action.action == "rate":
        if p.PERM_PROJECT_MEMBER_MANAGE_REGULAR not in ctx.permissions:
            raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="仅管理员可评价")
        if action.method is not None and action.method not in METHODS.get(topic(action.key), {}):
            raise AppError(status_code=422, code="INVALID_METHOD", message="请核对处理方法")
        if action.rating is not None:
            handled = bool(
                await session.scalar(
                    text("""
                UPDATE public.agent_completions SET rating=:rating, reviewer=:uid, method=:method
                WHERE task_key=:key AND revision=:version AND rating IS NULL AND assignee<>:uid
                  AND finished >= :since RETURNING 1
            """),
                    dict(
                        rating=action.rating,
                        method=action.method,
                        uid=ctx.user_id,
                        key=action.key,
                        version=action.version,
                        since=now - timedelta(days=30),
                    ),
                )
            )
    # Keep ongoing work reserved, including goals outside the scanner's permissions.
    occupied = {
        r.assignee: key
        for key, r in rows.items()
        if key.split(":")[0] in GOAL_RULES and (key not in sources or sources[key])
    }

    def order(key: str) -> tuple[bool, bool, float, str]:
        if key.split(":")[0] not in GOAL_RULES:
            return False, False, 0, key
        task = sources[key]
        return (
            True,
            not (task and task.high),
            task.due.timestamp() if task and task.due else float("inf"),
            key,
        )

    ordered = sorted(sources, key=order)

    def goal_choices() -> dict[str, list[UUID]]:
        # Ordinary tasks have already updated loads. Plan all visible goals together.
        choices: dict[str, list[UUID]] = {}
        for goal_key in ordered:
            goal_kind = goal_key.split(":")[0]
            if goal_kind not in GOAL_RULES or not sources[goal_key]:
                continue
            preferred, required = GOAL_RULES[goal_kind]
            eligible = [
                m
                for m in members.values()
                if required in p.PROJECT_ROLE_PERMISSIONS.get(m.role, ())
            ]
            previous = rows.get(goal_key)
            if previous:
                if not any(m.uid == previous.assignee for m in eligible):
                    occupied.pop(previous.assignee, None)
                elif (
                    previous.state != "assigned"
                    or p.PERM_PROJECT_MEMBER_MANAGE_REGULAR not in ctx.permissions
                    or (action and action.key == goal_key)
                ):
                    continue
            eligible.sort(key=lambda m: (m.role != preferred, loads[m.uid], m.uid))
            choices[goal_key] = [m.uid for m in eligible]
        return choices

    planned: dict[str, UUID] | None = None
    for key in ordered:
        task = sources[key]
        kind = key.split(":")[0]
        if kind not in RULES:
            continue
        old = rows.get(key)
        if not task:
            if old:
                changes.append(dict(key=key, uid=old.assignee, state="done"))
            continue
        role, permission = RULES[kind]
        candidates = [
            m for m in members.values() if permission in p.PROJECT_ROLE_PERMISSIONS.get(m.role, ())
        ]
        if key in pinned:
            candidates = [m for m in candidates if m.uid == pinned[key]]
        if kind in GOAL_RULES:
            if planned is None:
                occupied = match_goals(goal_choices(), occupied)
                planned = {goal: uid for uid, goal in occupied.items()}
            available = [m for m in candidates if occupied.get(m.uid, key) == key]
            if candidates and not available:
                task.owner += " · 排队中"
                task.reason += " · 有权限的成员均在跟进其他目标，空出后重新分派"
                task.actionable = p.PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions
                continue
            candidates = available
        if not candidates:
            task.owner += " · 待人工分派"
            continue
        state = "assigned"
        if planned and key in planned:
            person = members[planned[key]]
        elif old and any(m.uid == old.assignee for m in candidates):
            person = members[old.assignee]
        else:
            person = min(candidates, key=lambda m: (m.role != role, loads[m.uid], m.uid))
        if old and old.assignee == person.uid:
            state = old.state
        else:
            if old:
                loads[old.assignee] -= 1
            loads[person.uid] += 1
        priority = 1 if task.stage == "overdue" else 2 if task.high or task.stage == "due" else 3
        started = old.started if old and old.started else now
        if old and old.priority:
            priority = min(priority, old.priority)
        deadline, level = timing(started, now, priority)
        if level == 2 and key not in pinned and person.role != "project_admin":
            managers = [m for m in candidates if m.role == "project_admin"]
            if managers:
                loads[person.uid] -= 1
                person = min(managers, key=lambda m: (loads[m.uid], m.uid))
                loads[person.uid] += 1
                state = "review"
        task.priority = priority
        task.deadline = deadline
        task.level = level
        if level:
            task.reason += " · " + (
                "处理时限已过，升级督办" if level == 2 else "即将超时，请尽快处理"
            )
        if (
            action
            and action.action != "rate"
            and action.key == key
            and old
            and old.assignee == person.uid
        ):
            if ctx.user_id != person.uid:
                raise AppError(status_code=403, code="ACTION_FORBIDDEN", message="仅负责人可办理")
            if action.version == old.revision:
                if action.action == "accept" and state in ("assigned", "review"):
                    state = "accepted"
                    handled = True
                elif action.action == "review" and state == "accepted" and key not in pinned:
                    admins = [
                        m for m in candidates if m.role == "project_admin" and m.uid != ctx.user_id
                    ]
                    if admins:
                        loads[person.uid] -= 1
                        person = min(admins, key=lambda m: (loads[m.uid], m.uid))
                        loads[person.uid] += 1
                        state = "review"
                        handled = True
        if not old or (old.assignee, old.state, old.priority, old.level, old.position) != (
            person.uid,
            state,
            priority,
            level,
            person.role,
        ):
            changes.append(
                dict(
                    key=key,
                    uid=person.uid,
                    state=state,
                    started=started,
                    deadline=deadline,
                    priority=priority,
                    level=level,
                    position=person.role,
                    label=task.title + " · " + task.reference,
                )
            )
        if kind in GOAL_RULES:
            if planned and key in planned and planned[key] != person.uid:
                occupied.pop(planned[key], None)
            occupied[person.uid] = key
        if task.owner != person.name:
            task.owner += " · " + person.name
        task.assignment = state
        task.mine = person.uid == ctx.user_id
        task.can_review = (
            task.mine
            and state == "accepted"
            and key not in pinned
            and any(m.role == "project_admin" and m.uid != ctx.user_id for m in candidates)
        )
        task.actionable = task.mine or p.PERM_PROJECT_MEMBER_MANAGE_REGULAR in ctx.permissions
        if old:
            task.assignment_version = old.revision
    if action and not handled:
        raise AppError(status_code=409, code="TASK_CHANGED", message="任务已变更，请刷新核对")
    if changes:
        results = await session.execute(
            text("""
            WITH changed AS (
            INSERT INTO public.agent_assignments AS a(tenant_id,project_id,task_key,assignee,state,
                started,deadline,priority,level,position,label)
            SELECT :tid,:pid,x.key,x.uid,x.state,x.started,x.deadline,x.priority,
                coalesce(x.level,0),x.position,x.label
            FROM jsonb_to_recordset(CAST(:changes AS jsonb))
                AS x(key text,uid uuid,state text,started timestamptz,deadline timestamptz,
                     priority int,level int,position text,label text)
            ON CONFLICT(tenant_id,project_id,task_key) DO UPDATE SET
                assignee=excluded.assignee,state=excluded.state,revision=a.revision+1,updated_at=:now,
                started=coalesce(excluded.started,a.started),deadline=coalesce(excluded.deadline,a.deadline),
                priority=coalesce(excluded.priority,a.priority),level=excluded.level,
                position=coalesce(excluded.position,a.position),label=coalesce(excluded.label,a.label)
            RETURNING *), archived AS (
              INSERT INTO public.agent_completions(tenant_id,project_id,task_key,revision,label,
                  position,assignee,started,deadline,finished)
              SELECT tenant_id,project_id,task_key,revision,label,position,assignee,
                     started,deadline,:now
              FROM changed WHERE state='done' AND started IS NOT NULL
            ) SELECT task_key,revision FROM changed
        """),
            dict(params, now=now, changes=json.dumps(changes, default=str)),
        )
        for row in results:
            updated = sources[row.task_key]
            if updated:
                updated.assignment_version = row.revision
