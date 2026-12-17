"""Audit frozen citations, score offline routing and run additional QA in the F15 stack."""

import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.access.scope import ProjectScope
from app.agent.service import _build_agent_messages
from app.cli.main import DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID
from app.core.config import get_settings
from app.core.db import create_engine
from app.eval.runner import run_frozen_evaluation
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.protocols import ModelCall

ROUTES = {
    "lookup_vin_inspection": [
        "查这辆车的检测报告",
        "它的电池健康度是多少",
        "查一下里程",
        "查看车况等级",
    ],
    "query_auction_deal_summary": [
        "汇总各城市成交金额",
        "本月拍卖成交情况",
        "拍卖成交有多少台",
        "按地区统计拍卖结果",
    ],
    "query_warranty_claims": [
        "车辆历史理赔",
        "查一下质保索赔单",
        "列出电池理赔记录",
        "有过索赔吗",
    ],
    "create_after_sales_work_order": [
        "创建工单检查电池",
        "提交整备工单",
        "发起高优先级维修工单",
        "申请一张电池检测工单",
    ],
    "adjust_vehicle_reserve_price": [
        "将保留价改为150000元",
        "申请调价至98000元",
        "申请下调底价到135000元",
        "调整保留价为125000元",
    ],
}


async def main() -> None:
    settings = get_settings()
    if not settings.migrator_database_url.endswith("@127.0.0.1:35432/automind"):
        raise RuntimeError("Use the isolated F15 environment")
    engine = create_engine(settings.migrator_database_url)
    try:
        async with engine.connect() as conn:
            kb_id = (
                await conn.execute(
                    text(
                        "SELECT id FROM public.knowledge_bases "
                        "WHERE tenant_id=:tid AND project_id=:pid "
                        "AND name='华东二手车拍卖业务知识库'"
                    ),
                    {"tid": TENANT_A_ID, "pid": PROJECT_A1_ID},
                )
            ).scalar_one()
            row = (
                (
                    await conn.execute(
                        text("""
                WITH latest AS (
                    SELECT DISTINCT ON(request_id) * FROM public.messages
                    WHERE request_id ~ '^eval-Q[0-9]{2}$' AND role='assistant'
                      AND project_id=:pid AND tenant_id=:tid AND owner_user_id=:uid
                    ORDER BY request_id,created_at DESC
                )
                SELECT count(DISTINCT m.id) AS questions,
                    count(DISTINCT m.id) FILTER(WHERE m.status='active') AS answered,
                    count(DISTINCT m.id) FILTER(WHERE s.id IS NOT NULL) AS sourced,
                    count(s.id) AS citations,count(c.id) AS traced,
                    array_agg(DISTINCT m.prompt_version) AS prompts,
                    array_agg(DISTINCT m.retrieval_config_hash) AS retrieval
                FROM latest m LEFT JOIN public.message_sources s ON s.message_id=m.id
                  AND s.tenant_id=m.tenant_id AND s.project_id=m.project_id
                  AND s.owner_user_id=m.owner_user_id
                LEFT JOIN public.document_chunks c ON c.id=s.chunk_id
                  AND c.project_id=s.project_id AND c.tenant_id=s.tenant_id
                  AND c.document_id=s.document_id AND c.version_id=s.version_id
            """),
                        {
                            "pid": PROJECT_A1_ID,
                            "tid": TENANT_A_ID,
                            "uid": DEMO_USERS[4][0],
                        },
                    )
                )
                .mappings()
                .one()
            )
    finally:
        await engine.dispose()
    provider = FakeProvider(model_revision="fake-chat-v1")
    scope = ProjectScope(TENANT_A_ID, PROJECT_A1_ID, DEMO_USERS[4][0], frozenset())
    cases = []
    for tool, questions in ROUTES.items():
        for question in questions:
            call = ModelCall(scope, "f15-offline", len(cases) + 1, UUID(int=0), 10)
            messages = _build_agent_messages("LSVAM2026E9000101 " + question)
            response = await provider.generate(call, messages, 512)
            predicted = json.loads(response.text).get("tool_name")
            cases.append(
                {"instruction": question, "expected": tool, "actual": predicted}
            )
    summary = {
        "qa": dict(row),
        "model": "fake-chat-v1",
        "tested": len(cases),
        "correct": sum(c["expected"] == c["actual"] for c in cases),
    }
    print(summary)
    if row["questions"] != 54:
        raise RuntimeError("Frozen set incomplete")
    out = ROOT / "docs/pilot/artifacts/f15-opt2/quality.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({**summary, "cases": cases}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    holdout = await run_frozen_evaluation(
        tenant_id=TENANT_A_ID,
        project_id=PROJECT_A1_ID,
        kb_id=kb_id,
        user_id=DEMO_USERS[4][0],
        eval_path=ROOT / "scripts/f15_holdout.json",
    )
    out.with_name("holdout.json").write_text(
        json.dumps(holdout.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    asyncio.run(main())
