"""Keep only coarse counters in the project queue. Questions stay owner-scoped."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def topic_for(question: str) -> str:
    for name, tokens in (
        ("售后质保", ("质保", "延保", "理赔", "维修", "索赔")),
        ("付款交割", ("付款", "交割", "过户", "交车", "违约金")),
        ("库存处置", ("库存", "库龄", "调价", "保留价")),
        ("查定检测", ("查定", "检测", "车况", "电池")),
        ("拍卖交易", ("拍卖", "保证金", "竞拍")),
    ):
        if any(token in question for token in tokens):
            return name
    return "其他业务"


async def record_gap(session: AsyncSession, kb_id: UUID, question: str) -> None:
    await session.execute(
        text("""
        INSERT INTO public.knowledge_gaps AS g (tenant_id, project_id, kb_id, topic)
        SELECT tenant_id, project_id, id, :topic FROM public.knowledge_bases WHERE id = :kb
        ON CONFLICT (kb_id, topic) DO UPDATE SET hits = g.hits + 1, last_seen = clock_timestamp()
    """),
        {"kb": kb_id, "topic": topic_for(question)},
    )
