"""Read-only warranty evidence for a scoped claim."""

import re
from datetime import date, datetime, time
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.disposition import BEIJING
from app.core.errors import AppError


class PolicyClause(BaseModel):
    document_id: UUID
    version_id: UUID
    chunk_id: UUID
    display_name: str
    version_no: int
    effective_from: datetime | None
    effective_to: datetime | None
    section_path: str
    page_start: int | None
    chunk_index: int
    content: str
    review: list[str]
    required_materials: list[str]


def required_materials(content: str) -> list[str]:
    """Recognize explicit lists and the existing after-sales warranty clause only."""
    items: list[str] = []
    if "发生质保范围内故障时，车主凭电子保单与保养记录在指定合作网点定损维修" in content:
        items.extend(["电子保单", "保养记录"])
    for line in content.splitlines():
        match = re.fullmatch(r"必需材料[：:]\s*([\w、 ]+)。?", line.strip())
        if not match or re.search(r"或|任选|选填|可选|如有|免交|无需|不必", line):
            continue
        names = [name.strip() for name in match[1].split("、")]
        if all(1 <= len(name) <= 48 for name in names):
            items.extend(names)
    return list(dict.fromkeys(items))


class PolicyResult(BaseModel):
    model_name: str
    business_date: date
    region: str
    clauses: list[PolicyClause]
    truncated: bool


def scope_review(tags: list[str], model: str, region: str) -> list[str] | None:
    """None excludes conflicting scopes. Missing metadata requires human review."""
    review = []
    for key, value, wildcard in (("车型", model, "全车型"), ("地区", region, "全国")):
        values = {
            tag.split(":", 1)[1].strip().casefold() for tag in tags if tag.startswith(key + ":")
        }
        if not values:
            review.append(f"政策未标注{key}")
        elif wildcard not in values and value.casefold() not in values:
            return None
    return review


def has_clause_text(content: str, title: str, section: str) -> bool:
    return any(
        line.strip() and not line.lstrip().startswith("#") and line.strip() not in (title, section)
        for line in content.splitlines()
    )


async def match_policies(
    session: AsyncSession, claim_no: str, region: str, business_date: date | None
) -> PolicyResult:
    claim = (
        (
            await session.execute(
                text("""
        SELECT model_name, reported_at FROM public.analytics_warranty_claims
        WHERE claim_no = :claim_no
    """),
                {"claim_no": claim_no},
            )
        )
        .mappings()
        .one_or_none()
    )
    if claim is None:
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Claim not found")
    day = business_date or claim["reported_at"]
    start = datetime.combine(day, time.min, BEIJING)
    end = datetime.combine(day, time.max, BEIJING)
    clauses = []
    rows = await session.stream(
        text("""
        SELECT d.id AS document_id, dv.id AS version_id, dv.display_name, dv.version_no,
               dv.effective_from, dv.effective_to, dv.tags, c.id AS chunk_id,
               c.section_path, c.page_start, c.chunk_index, c.content
        FROM public.documents d
        JOIN public.knowledge_bases kb ON kb.id = d.kb_id AND kb.status = 'active'
        JOIN public.document_versions dv ON dv.id = d.published_version_id AND dv.document_id = d.id
        JOIN public.document_chunks c ON c.document_id = d.id AND c.version_id = dv.id
            AND c.generation_id = kb.active_generation_id
        JOIN public.document_builds b ON b.id = c.build_id AND b.is_selected
        WHERE d.status = 'active' AND dv.status = 'published'
          AND (dv.category IN ('warranty', '质保政策') OR 'warranty' = ANY(dv.tags))
          AND (dv.effective_from IS NULL OR dv.effective_from <= :end_at)
          AND (dv.effective_to IS NULL OR dv.effective_to >= :start_at)
          AND c.content ~ '质保|延保|保修|理赔|索赔|赔付|免赔|保障范围|必需材料'
        ORDER BY (EXISTS (SELECT 1 FROM unnest(dv.tags) t WHERE t LIKE '车型:%')
              AND EXISTS (SELECT 1 FROM unnest(dv.tags) t WHERE t LIKE '地区:%')
              AND dv.effective_from IS NOT NULL AND dv.effective_from <= :start_at
              AND (dv.effective_to IS NULL OR dv.effective_to >= :end_at)) DESC,
              dv.effective_from DESC NULLS LAST, d.id, c.chunk_index
    """),
        {"start_at": start, "end_at": end},
    )
    try:
        async for row in rows.mappings():
            if not has_clause_text(row["content"], row["display_name"], row["section_path"]):
                continue
            review = scope_review(row["tags"], claim["model_name"], region)
            if review is None:
                continue
            if row["effective_from"] is None:
                review.append("政策未标注生效日")
            if (row["effective_from"] and row["effective_from"] > start) or (
                row["effective_to"] and row["effective_to"] < end
            ):
                review.append("仅覆盖当日部分时段")
            clauses.append(
                PolicyClause(
                    **row, review=review, required_materials=required_materials(row["content"])
                )
            )
            if len(clauses) == 21:
                break
    finally:
        await rows.close()
    return PolicyResult(
        model_name=claim["model_name"],
        region=region,
        business_date=day,
        clauses=clauses[:20],
        truncated=len(clauses) > 20,
    )
