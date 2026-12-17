"""Read-only policy comparison and the project knowledge maintenance queue."""

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from itertools import zip_longest
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.storage import ObjectStorage
from app.knowledge.validation import normalize_tags, validate_effective_range

BEIJING = timezone(timedelta(hours=8))
MAX_LENGTH = 60000


class Terms(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    tags: list[str]
    effective_from: AwareDatetime | None
    effective_to: AwareDatetime | None


class Edition(Terms):
    id: UUID
    document_id: UUID
    title: str
    display_name: str
    kb_id: UUID
    kb_name: str
    version_no: int
    revision: int
    status: str
    validity: str
    filename: str


class Gap(BaseModel):
    kb_id: UUID
    kb_name: str
    topic: str
    hits: int
    handled: int
    last_seen: datetime


class Question(BaseModel):
    kb_name: str
    question: str
    hits: int


class Board(BaseModel):
    editions: list[Edition]
    gaps: list[Gap]
    questions: list[Question]


class Draft(Terms):
    content: str = Field(min_length=1, max_length=MAX_LENGTH, pattern=r"\S")


class PreviewRequest(BaseModel):
    base: UUID
    target: UUID | None = None
    draft: Draft | None = None


class Change(BaseModel):
    kind: Literal["新增", "删除", "修改"]
    before: str
    after: str
    old_line: int | None
    new_line: int | None


class Point(BaseModel):
    kind: str
    value: str
    line: int


class Impact(BaseModel):
    number: str
    day: date
    model: str
    region: str | None
    scope: str


class Preview(BaseModel):
    changes: list[Change]
    before: list[Point]
    after: list[Point]
    conflicts: list[str]
    impacts: list[Impact]
    summary: str
    action: str


def validity(start: datetime | None, end: datetime | None, now: datetime) -> str:
    if start and start > now:
        return "未生效"
    if end and end < now:
        return "已失效"
    if end and end <= now + timedelta(days=30):
        return "即将失效"
    return "有效"


async def editions(session: AsyncSession) -> list[Edition]:
    rows = await session.execute(
        text("""
        SELECT v.id, d.id AS document_id, d.title, d.revision, v.display_name, v.filename,
               v.version_no, v.status, v.category, v.tags, v.effective_from, v.effective_to,
               k.id AS kb_id, k.name AS kb_name
        FROM public.document_versions v
        JOIN public.documents d ON d.id=v.document_id AND d.status='active'
        JOIN public.knowledge_bases k ON k.id=d.kb_id AND k.status='active'
        WHERE (v.status='published' AND v.id=d.published_version_id)
           OR (v.status='superseded' AND v.published_at IS NOT NULL
               AND (v.history_expires_at IS NULL OR v.history_expires_at > now()))
        ORDER BY k.name, d.title, d.id, v.version_no DESC
    """)
    )
    now = datetime.now(BEIJING)
    return [
        Edition(**r, validity=validity(r["effective_from"], r["effective_to"], now))
        for r in rows.mappings()
    ]


async def board(session: AsyncSession) -> Board:
    gaps = await session.execute(
        text("""
        SELECT g.*, k.name AS kb_name FROM public.knowledge_gaps g
        JOIN public.knowledge_bases k ON k.id=g.kb_id AND k.status='active'
        WHERE hits>handled ORDER BY hits-handled DESC, last_seen DESC
    """)
    )
    questions = await session.execute(
        text("""
        SELECT k.name AS kb_name, u.content AS question, count(*) AS hits
        FROM public.messages a
        JOIN public.messages u ON u.conversation_id=a.conversation_id
            AND u.request_id=a.request_id AND u.role='user' AND u.status='active'
        JOIN public.conversations c ON c.id=a.conversation_id
        JOIN public.knowledge_bases k ON k.id=c.kb_id AND k.status='active'
        WHERE a.role='assistant' AND a.status='insufficient_evidence'
          AND u.content IS NOT NULL AND a.owner_user_id=current_setting('app.user_id')::uuid
        GROUP BY k.id, k.name, u.content ORDER BY hits DESC, max(a.created_at) DESC LIMIT 30
    """)
    )
    return Board(
        editions=await editions(session),
        gaps=[Gap(**r) for r in gaps.mappings()],
        questions=[Question(**r) for r in questions.mappings()],
    )


async def version_text(session: AsyncSession, storage: ObjectStorage, version: UUID) -> str:
    row = (
        (
            await session.execute(
                text("""
        SELECT v.storage_key,v.storage_version_id,v.checksum_sha256,v.filename,v.size_bytes
        FROM public.document_versions v
        JOIN public.documents d ON d.id=v.document_id AND d.status='active'
        JOIN public.knowledge_bases k ON k.id=d.kb_id AND k.status='active'
        WHERE v.id=:id AND ((v.status='published' AND v.id=d.published_version_id)
           OR (v.status='superseded' AND v.published_at IS NOT NULL
               AND (v.history_expires_at IS NULL OR v.history_expires_at > now())))
    """),
                {"id": version},
            )
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="版本已不可访问")
    if row["filename"].lower().endswith((".md", ".txt")):
        if row["size_bytes"] > MAX_LENGTH * 4:
            raise AppError(status_code=422, code="POLICY_SIZE", message="请拆分长制度后再对比")
        with await storage.open_stream(row["storage_key"], row["storage_version_id"]) as stream:
            raw = stream.read()
        if hashlib.sha256(raw).hexdigest() != row["checksum_sha256"]:
            raise AppError(status_code=409, code="SOURCE_CHANGED", message="版本校验失败")
        content = raw.decode("utf-8-sig")
    else:
        result = await session.execute(
            text("""
            SELECT content FROM public.document_chunks WHERE build_id=(
                SELECT id FROM public.document_builds WHERE version_id=:id AND is_selected
                ORDER BY created_at DESC LIMIT 1
            ) ORDER BY chunk_index
        """),
            {"id": version},
        )
        content = "\n".join(result.scalars())
    if not content.strip() or len(content) > MAX_LENGTH or len(content.splitlines()) > 2000:
        raise AppError(
            status_code=422, code="POLICY_SIZE", message="原文为空或超过 6 万字 / 2000 行"
        )
    return content


def diff(before: str, after: str) -> list[Change]:
    old, new = before.splitlines(), after.splitlines()
    if len(new) > 2000:
        raise AppError(status_code=422, code="POLICY_SIZE", message="草稿超过 2000 行")
    changes = []
    for op, i, j, k, end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for left, right in zip_longest(range(i, j), range(k, end)):
            changes.append(
                Change(
                    kind="新增" if left is None else "删除" if right is None else "修改",
                    before=old[left] if left is not None else "",
                    after=new[right] if right is not None else "",
                    old_line=left + 1 if left is not None else None,
                    new_line=right + 1 if right is not None else None,
                )
            )
    return changes


PATTERNS = {
    "金额": r"\d[\d,]*(?:\.\d+)?\s*万?元",
    "期限": r"(?<!\d)\d{1,3}\s*(?:个)?(?:工作日|自然日|天|小时|日|月|年)",
    "材料": r"必需材料[：:][^。；\n]+|\d+\s*(?:份|项|件)(?:材料|凭证|附件)|电子保单与保养记录",
    "范围": r"(?:适用范围|适用地区|适用车型|适用于)[：:]?[^。；\n]+",
}


def points(content: str) -> list[Point]:
    return [
        Point(kind=kind, value=m.group(), line=index)
        for index, line in enumerate(content.splitlines(), 1)
        for kind, pattern in PATTERNS.items()
        for m in re.finditer(pattern, line)
    ]


def domain(terms: Terms) -> str:
    if terms.category in ("warranty", "质保政策", "售后索赔") or "warranty" in terms.tags:
        return "质保"
    if terms.category in ("delivery", "拍卖交割制度", "交割") or "delivery" in terms.tags:
        return "交割"
    return terms.category


def values(terms: Terms, name: str) -> set[str]:
    tags = {t.split(":", 1)[1].strip().casefold() for t in terms.tags if t.startswith(name + ":")}
    tags.discard("")
    wildcard = "全国" if name == "地区" else "全车型"
    return set() if wildcard in tags else tags


def overlaps(a: Terms, b: Terms) -> bool:
    if domain(a) != domain(b):
        return False
    if (a.effective_to and b.effective_from and a.effective_to < b.effective_from) or (
        b.effective_to and a.effective_from and b.effective_to < a.effective_from
    ):
        return False
    for name in ("地区", "车型"):
        x, y = values(a, name), values(b, name)
        if x and y and not x.intersection(y):
            return False
    return True


def applies(terms: Terms, day: date, model: str, region: str | None) -> str:
    if terms.effective_from and day < terms.effective_from.astimezone(BEIJING).date():
        return ""
    if terms.effective_to and day > terms.effective_to.astimezone(BEIJING).date():
        return ""
    models, regions = values(terms, "车型"), values(terms, "地区")
    if models and model.casefold() not in models:
        return ""
    if regions and region and region.casefold() not in regions:
        return ""
    if (regions and not region) or any(
        not any(t.startswith(name + ":") and t.split(":", 1)[1].strip() for t in terms.tags)
        for name in ("车型", "地区")
    ):
        return "待核实"
    return "命中"


async def impact(session: AsyncSession, old: Terms, new: Terms) -> list[Impact]:
    results = []
    for business in sorted({domain(old), domain(new)}):
        if business == "质保":
            sql = """
                SELECT w.claim_no AS number,w.model_name AS model,
                     coalesce((r.payload->'citation'->>'business_date')::date,w.reported_at) AS day,
                     r.payload->'citation'->>'region' AS region
                FROM public.analytics_warranty_claims w
                LEFT JOIN LATERAL (
                    SELECT payload FROM public.claim_reviews WHERE claim_id=w.id
                    AND payload->'citation'->>'region' IS NOT NULL ORDER BY revision DESC LIMIT 1
                ) r ON true WHERE w.status='open' ORDER BY w.reported_at DESC
            """
        elif business == "交割":
            sql = """
                SELECT a.deal_no AS number,a.model_name AS model,a.region,a.deal_date AS day
                FROM public.analytics_auction_deals a
                LEFT JOIN public.delivery_records d ON d.deal_id=a.id
                WHERE a.deal_status='completed' AND d.finished_at IS NULL ORDER BY a.deal_date DESC
            """
        else:
            continue
        rows = await session.execute(text(sql))
        for row in rows.mappings():
            labels = []
            for label, terms in (("旧", old), ("新", new)):
                if domain(terms) == business:
                    state = applies(terms, row["day"], row["model"], row["region"])
                    if state:
                        labels.append(label + state)
            if labels:
                results.append(Impact(**row, scope=business + " · " + " / ".join(labels)))
    return results


async def preview(session: AsyncSession, storage: ObjectStorage, body: PreviewRequest) -> Preview:
    available = await editions(session)
    base = next((v for v in available if v.id == body.base), None)
    if not base or (body.target is None) == (body.draft is None):
        raise AppError(status_code=422, code="INVALID_INPUT", message="请选择有效的对比版本或草稿")
    new: Terms
    if body.draft:
        if base.status != "published":
            raise AppError(
                status_code=409, code="SOURCE_CHANGED", message="请从当前发布版本创建草稿"
            )
        new = body.draft
        new.tags = normalize_tags(new.tags)
        validate_effective_range(new.effective_from, new.effective_to)
        content = body.draft.content
    else:
        target = next(
            (
                v
                for v in available
                if v.id == body.target
                and v.document_id == base.document_id
                and v.version_no > base.version_no
            ),
            None,
        )
        if not target:
            raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="新版本不可访问")
        new = target
        content = await version_text(session, storage, target.id)
    original = await version_text(session, storage, base.id)
    changes = diff(original, content)
    before, after = points(original), points(content)
    for label in ("category", "tags", "effective_from", "effective_to"):
        a, b = getattr(base, label), getattr(new, label)
        if a != b:
            key = {
                "category": "分类",
                "tags": "适用标签",
                "effective_from": "生效",
                "effective_to": "失效",
            }[label]
            changes.append(
                Change(
                    kind="修改",
                    before=f"{key} {a}",
                    after=f"{key} {b}",
                    old_line=None,
                    new_line=None,
                )
            )
    candidates = {
        v.id: v
        for v in available
        if v.status == "published" and v.document_id != base.document_id and overlaps(v, new)
    }
    conflicts = []
    if candidates:
        rows = await session.execute(
            text("""
            SELECT c.version_id,c.content,c.chunk_index FROM public.document_chunks c
            JOIN public.knowledge_bases k ON k.id=c.kb_id AND c.generation_id=k.active_generation_id
            JOIN public.document_builds b ON b.id=c.build_id AND b.is_selected
            WHERE c.version_id=ANY(CAST(:ids AS uuid[]))
            ORDER BY c.version_id,c.chunk_index
        """),
            {"ids": list(candidates)},
        )
        found = set()
        keys = {p.kind for p in after}
        facts = {(p.kind, p.value) for p in after}
        for r in rows.mappings():
            v = candidates[r["version_id"]]
            if v.id in found:
                continue
            for point in points(r["content"]):
                if point.kind in keys and (point.kind, point.value) not in facts:
                    conflicts.append(
                        f"{v.title} V{v.version_no} · 片段 {r['chunk_index'] + 1} · "
                        f"{point.kind} {point.value} 与新稿不同，请核对适用对象"
                    )
                    found.add(v.id)
                    break
    cases = await impact(session, base, new) if changes else []
    summary = "、".join(
        f"{kind} {sum(c.kind == kind for c in changes)} 处" for kind in ("新增", "删除", "修改")
    )
    action = []
    for kind, instruction in (
        ("金额", "复算费用和赔付标准"),
        ("期限", "核对在办单据的办理期限"),
        ("材料", "更新材料核验清单"),
        ("范围", "确认新增与排除的适用对象"),
    ):
        previous = list(dict.fromkeys(p.value for p in before if p.kind == kind))
        revised = list(dict.fromkeys(p.value for p in after if p.kind == kind))
        if previous == revised:
            continue
        left = "、".join(previous[:3])[:90] or "未识别"
        right = "、".join(revised[:3])[:90] or "未识别"
        summary += f"。{kind}由「{left}」变为「{right}」"
        action.append(instruction)
    if conflicts:
        action.append("逐条核对冲突候选")
    if cases:
        action.append("请经办人复核在办案件的业务日期和适用地区，保留原办理依据")
    if not changes:
        action.append("未发现变化，无需重复发布")
    elif not action:
        action.append("核实适用范围与生效日期后再发布")
    return Preview(
        changes=changes,
        before=before,
        after=after,
        conflicts=conflicts,
        impacts=cases,
        summary=summary,
        action="。".join(action),
    )
