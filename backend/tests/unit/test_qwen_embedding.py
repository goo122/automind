"""Unit tests for QwenAdapter HTTP batching, redirect block, and HNSW routing."""

from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest

from app.access.scope import ProjectScope
from app.model_gateway.adapters import QwenAdapter
from app.model_gateway.gateway import QWEN_EMBED_V3_PROFILE_ID, QWEN_EMBED_V3_SPACE_ID
from app.model_gateway.protocols import GatewayError, ModelCall
from app.retrieval.hybrid import _build_vector_sql

TENANT_A_ID = uuid4()
PROJECT_A1_ID = uuid4()


async def test_qwen_adapter_batches_and_preserves_order() -> None:
    """Verify QwenAdapter batches at 10 inputs, sends dimensions/float, and reorders by index."""
    recorded_payloads: list[dict[str, object]] = []
    recorded_auth: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/embeddings")
        recorded_auth.append(request.headers.get("Authorization", ""))
        body = json.loads(request.content.decode("utf-8"))
        recorded_payloads.append(body)
        batch_inputs = body["input"]
        assert isinstance(batch_inputs, list)
        batch_offset = sum(len(p["input"]) for p in recorded_payloads[:-1])  # type: ignore[arg-type]
        items = []
        for idx in reversed(range(len(batch_inputs))):
            marker = float(batch_offset + idx + 1)
            items.append({"index": idx, "embedding": [marker, marker * 2.0, 0.5]})
        return httpx.Response(200, json={"data": items})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        adapter = QwenAdapter(
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-qwen-key",
            model_name="text-embedding-v3",
            endpoint_class="cloud_public",
            client=client,
            embedding_dimension=1024,
        )
        call = ModelCall(
            scope=ProjectScope(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                user_id=uuid4(),
                permissions=frozenset({"project:qa:query"}),
            ),
            request_id="qwen-batch-test",
            call_seq=1,
            profile_id=QWEN_EMBED_V3_PROFILE_ID,
            timeout_seconds=10.0,
        )
        texts = [f"item-{i}" if i != 5 else "   " for i in range(23)]
        vectors = await adapter.embed(call, texts, purpose="document")

    assert len(recorded_payloads) == 3
    assert [len(p["input"]) for p in recorded_payloads] == [10, 10, 3]  # type: ignore[arg-type]
    assert recorded_payloads[0]["input"][5] == " "  # type: ignore[index]
    for payload in recorded_payloads:
        assert payload["model"] == "text-embedding-v3"
        assert payload["dimensions"] == 1024
        assert payload["encoding_format"] == "float"
    assert recorded_auth == ["Bearer test-qwen-key"] * 3

    assert len(vectors) == 23
    assert [vec[0] for vec in vectors] == [float(i + 1) for i in range(23)]


async def test_qwen_adapter_rejects_redirect() -> None:
    """Verify QwenAdapter blocks HTTP 3xx redirects as an outbound security policy violation."""

    def _redirect_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://127.0.0.1/evil"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_redirect_handler),
        follow_redirects=False,
    ) as client:
        adapter = QwenAdapter(
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-qwen-key",
            model_name="text-embedding-v3",
            endpoint_class="cloud_public",
            client=client,
            embedding_dimension=1024,
        )
        call = ModelCall(
            scope=ProjectScope(
                tenant_id=TENANT_A_ID,
                project_id=PROJECT_A1_ID,
                user_id=uuid4(),
                permissions=frozenset(),
            ),
            request_id="qwen-redirect-test",
            call_seq=1,
            profile_id=QWEN_EMBED_V3_PROFILE_ID,
            timeout_seconds=5.0,
        )
        with pytest.raises(GatewayError) as exc_info:
            await adapter.embed(call, ["hello"], purpose="query")
        assert exc_info.value.code == "OUTBOUND_POLICY_DENIED"


def test_qwen_embedding_hnsw_vector_sql_routing() -> None:
    """Verify hybrid retrieval selects Qwen 1024d space SQL route cleanly."""
    sql, extra = _build_vector_sql(
        dimension=1024,
        space_id=QWEN_EMBED_V3_SPACE_ID,
        filter_sql="",
    )
    assert extra == {}
    assert str(QWEN_EMBED_V3_SPACE_ID) in sql
