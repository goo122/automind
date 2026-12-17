"""Tests for deterministic FakeProvider behavior and simulated error modes."""

from __future__ import annotations

import json
import math
from uuid import UUID

import pytest

from app.access.scope import ProjectScope
from app.agent.service import _build_agent_messages
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.protocols import (
    ChatMessage,
    GatewayRateLimitError,
    GatewayTimeoutError,
    ModelCall,
)
from app.qa.prompt_guard import resolve_answer_source


def test_previous_hybrid_general_messages_keep_their_source() -> None:
    assert resolve_answer_source("active", "qa_hybrid_general_v1") == "general_knowledge"


async def test_no_implicit_vehicle_for_price_change() -> None:
    messages = _build_agent_messages("将底价改为98000元")
    result = await FakeProvider().generate(_sample_call(), messages, 512)
    assert json.loads(result.text)["status"] == "rejected"


async def test_payment_synonym_quotes_actual_deadline() -> None:
    prompt = (
        "<question>成交后几天要付清尾款？</question>\n"
        '<untrusted_evidence id="E1">\n交割规则\n'
        "成交确认后，尾款须在 2 个工作日内支付。\n</untrusted_evidence>"
    )
    result = await FakeProvider().generate(_sample_call(), [ChatMessage("user", prompt)], 200)
    assert "2 个工作日" in json.loads(result.text)["answer"]


@pytest.mark.parametrize("question", ["分城市看拍卖结果", "统计各区域拍卖数据"])
async def test_auction_summary_synonyms(question: str) -> None:
    result = await FakeProvider().generate(_sample_call(), _build_agent_messages(question), 512)
    assert json.loads(result.text)["tool_name"] == "query_auction_deal_summary"


@pytest.mark.parametrize(
    ("question", "price"),
    [
        ("申请下调底价到135000元", 135000),
        ("把底价改为13.5万元", 135000),
        ("查看保留价", None),
        ("不要调整底价到90000元", None),
        ("底价下调500元", None),
        ("申请调价", None),
        ("申请调价至90000元或95000元", None),
    ],
)
async def test_price_requires_explicit_target(question: str, price: int | None) -> None:
    messages = _build_agent_messages("LSVAM2026E9000101 " + question)
    result = json.loads((await FakeProvider().generate(_sample_call(), messages, 512)).text)
    if price is None:
        assert result["status"] == "rejected"
    else:
        assert result["tool_name"] == "adjust_vehicle_reserve_price"
        assert result["arguments"]["new_reserve_price_yuan"] == price


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("EV-8 出险后几小时内必须报案？", "24 小时"),
        ("EV-80 出险后几小时内必须报案？", None),
        ("EV-8 的轮胎建议气压是多少？", None),
    ],
)
async def test_document_code_requires_supporting_body(question: str, answer: str | None) -> None:
    prompt = (
        f"<question>{question}</question>\n"
        '<untrusted_evidence id="E1">\n指南 | codes=EV-8\n'
        "出险后须在 24 小时内报案。\n</untrusted_evidence>"
    )
    result = await FakeProvider().generate(_sample_call(), [ChatMessage("user", prompt)], 200)
    parsed = json.loads(result.text)
    if answer:
        assert answer in parsed["answer"]
    else:
        assert parsed["status"] == "insufficient_evidence"


def _sample_call() -> ModelCall:
    return ModelCall(
        scope=ProjectScope(
            tenant_id=UUID("00000000-0000-4000-8000-000000000001"),
            project_id=UUID("00000000-0000-4000-8000-000000000002"),
            user_id=UUID("00000000-0000-4000-8000-000000000003"),
            permissions=frozenset({"qa:query"}),
        ),
        request_id="req-fake-test",
        call_seq=1,
        profile_id=UUID("00000000-0000-4000-8000-000000000004"),
        timeout_seconds=5.0,
    )


async def test_fake_provider_embedding_determinism_and_norm() -> None:
    provider = FakeProvider(dimension=1024, mode="normal")
    call = _sample_call()

    vecs_a = await provider.embed(call, ["模拟拍卖交割手册", "AM-X7"], purpose="document")
    vecs_b = await provider.embed(call, ["模拟拍卖交割手册", "AM-X7"], purpose="document")

    assert len(vecs_a) == 2
    assert len(vecs_a[0]) == 1024
    assert vecs_a == vecs_b
    norm = math.sqrt(sum(v * v for v in vecs_a[0]))
    assert 0.99 <= norm <= 1.01


async def test_fake_provider_generation_and_rerank() -> None:
    provider = FakeProvider(mode="normal")
    call = _sample_call()

    gen = await provider.generate(
        call,
        [ChatMessage(role="user", content="成交后由谁核验材料？")],
        max_output_tokens=200,
    )
    parsed = json.loads(gen.text)
    assert parsed["status"] == "answered"
    assert parsed["cited_evidence_ids"] == ["E1"]
    assert gen.input_tokens and gen.output_tokens

    ranks = await provider.rank(call, "交割材料", ["外观检测", "交割材料核验"])
    assert list(ranks) == [1, 0]


@pytest.mark.parametrize(
    "eligible_row",
    ["| SVC-08 | 车辆登记证书 | 留存复印件 |", "SVC-08\n车辆登记证书\n留存复印件"],
    ids=["structured-table", "legacy-pdf-text"],
)
async def test_fake_provider_quotes_relevant_row_from_end_of_evidence(eligible_row: str) -> None:
    prompt = (
        "<question>过户材料 SVC-08 需要如何留存？</question>\n"
        '<untrusted_evidence id="E1">\n材料手册元数据\n'
        "# 车辆资料目录\n第一章\n第二章\n第三章\n第四章\n"
        "| SVC-01 | 保险单 | 核对有效期 |\n"
        f"{eligible_row}\n</untrusted_evidence>"
    )
    result = await FakeProvider().generate(_sample_call(), [ChatMessage("user", prompt)], 200)
    parsed = json.loads(result.text)

    assert parsed["status"] == "answered"
    assert parsed["cited_evidence_ids"] == ["E1"]
    assert "车辆登记证书" in parsed["answer"]
    assert "留存复印件" in parsed["answer"]
    assert "SVC-01" not in parsed["answer"]


async def test_fake_provider_failure_modes() -> None:
    call = _sample_call()

    with pytest.raises(GatewayTimeoutError):
        await FakeProvider(mode="timeout").generate(
            call, [ChatMessage(role="user", content="hi")], 100
        )

    with pytest.raises(GatewayRateLimitError):
        await FakeProvider(mode="rate_limit").embed(call, ["hi"], purpose="query")

    hallucinated = await FakeProvider(mode="hallucinated_citation").generate(
        call, [ChatMessage(role="user", content="hi")], 100
    )
    assert json.loads(hallucinated.text)["cited_evidence_ids"] == ["E999"]
