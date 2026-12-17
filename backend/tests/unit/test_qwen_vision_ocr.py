"""Unit tests for GatewayVisionOcrProvider, truncation page guard, and factory wiring."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import httpx
import pymupdf
import pytest

from app.access.scope import ProjectScope
from app.core.config import Settings
from app.ingestion.ocr import (
    GatewayVisionOcrProvider,
    MockOcrProvider,
    create_ocr_provider,
)
from app.model_gateway.adapters import QwenAdapter
from app.model_gateway.gateway import QWEN_VL_OCR_PROFILE_ID
from app.model_gateway.protocols import GatewayError, Generation, ModelCall


def _build_raster_pdf(pages: int) -> bytes:
    """Create a multi-page digital PDF containing embedded PNG images (for OCR tests)."""
    doc = pymupdf.open()
    for idx in range(pages):
        src = pymupdf.open()
        p_src = src.new_page(width=240, height=160)
        p_src.insert_text((20, 60), f"Scan Page {idx + 1}", fontsize=14)
        png_bytes = p_src.get_pixmap(dpi=72, alpha=False).tobytes("png")
        src.close()

        page = doc.new_page(width=240, height=160)
        page.insert_image(page.rect, stream=png_bytes)
    out = bytes(doc.tobytes())
    doc.close()
    return out


@dataclass
class _RecordedGatewayCall:
    profile_id: UUID
    request_id: str
    call_seq: int
    data_class: str
    png_len: int


class _FakeOcrGateway:
    """Stub ModelGatewayService recording ocr_image calls and returning canned replies."""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[_RecordedGatewayCall] = []

    async def ocr_image(
        self,
        *,
        scope: ProjectScope,
        profile_id: UUID,
        request_id: str,
        call_seq: int,
        image_png_bytes: bytes,
        prompt: str,
        data_class: str = "confidential",
        max_output_tokens: int = 4096,
        timeout_seconds: float = 45.0,
    ) -> Generation:
        _ = (scope, prompt, max_output_tokens, timeout_seconds)
        self.calls.append(
            _RecordedGatewayCall(
                profile_id=profile_id,
                request_id=request_id,
                call_seq=call_seq,
                data_class=data_class,
                png_len=len(image_png_bytes),
            )
        )
        reply = self._replies.pop(0) if self._replies else "有效页内容超过十五个可见字符用于测试"
        return Generation(
            text=reply,
            model_revision="qwen-vl-ocr",
            input_tokens=300,
            output_tokens=60,
        )


async def test_gateway_vision_ocr_extracts_multipage_via_gateway() -> None:
    """Verify GatewayVisionOcrProvider renders PNG pages and delegates each page to gateway."""
    pdf_bytes = _build_raster_pdf(2)
    stub_gw = _FakeOcrGateway(
        [
            "```markdown\n# 第一页\n车辆 VIN: LSV001，电池 SOH 92%\n```",
            "## 补充说明\n| 项目 | 标准 |\n| --- | --- |\n| 保证金 | 2600 元 |",
        ]
    )
    provider = GatewayVisionOcrProvider(
        gateway=stub_gw,  # type: ignore[arg-type]
        profile_id=QWEN_VL_OCR_PROFILE_ID,
        max_pages=20,
        render_dpi=96,
        timeout_seconds=15.0,
    )
    scope = ProjectScope(
        tenant_id=uuid4(),
        project_id=uuid4(),
        user_id=uuid4(),
        permissions=frozenset({"worker:ingest"}),
    )

    res = await provider.extract_pdf_bytes_async(
        pdf_bytes,
        "scan.pdf",
        scope=scope,
        request_id="ocr-req-1",
        data_class="confidential",
    )
    assert res.page_count == 2
    assert res.processed_pages == 2
    assert res.truncated is False
    assert res.confidence == 0.92
    assert res.engine == "gateway_vision:qwen-vl-ocr"
    assert "## 第 1 页" in res.text
    assert "## 第 2 页" in res.text
    assert "LSV001" in res.text
    assert "2600 元" in res.text
    assert "```" not in res.text

    assert len(stub_gw.calls) == 2
    assert [c.call_seq for c in stub_gw.calls] == [100, 101]
    assert all(c.profile_id == QWEN_VL_OCR_PROFILE_ID for c in stub_gw.calls)
    assert all(c.data_class == "confidential" for c in stub_gw.calls)
    assert all(c.png_len > 100 for c in stub_gw.calls)


async def test_gateway_vision_ocr_blocks_auto_publish_on_21_page_truncation() -> None:
    """Verify 21-page PDF capped at 20 pages sets truncated=True and confidence < 0.85."""
    pdf_21 = _build_raster_pdf(21)
    stub_gw = _FakeOcrGateway(["识别文本有效内容超过十五个可见字符的汽车文档示例"] * 20)
    provider = GatewayVisionOcrProvider(
        gateway=stub_gw,  # type: ignore[arg-type]
        max_pages=20,
        render_dpi=72,
    )
    scope = ProjectScope(
        tenant_id=uuid4(),
        project_id=uuid4(),
        user_id=uuid4(),
        permissions=frozenset({"worker:ingest"}),
    )

    res = await provider.extract_pdf_bytes_async(
        pdf_21,
        "long_21_pages.pdf",
        scope=scope,
        request_id="ocr-trunc-1",
    )
    assert len(stub_gw.calls) == 20
    assert res.page_count == 21
    assert res.processed_pages == 20
    assert res.truncated is True
    assert res.confidence <= 0.70
    assert res.confidence < 0.85
    assert "OCR 截断提示" in res.text

    # MockOcrProvider enforces the exact same truncation protection
    mock_res = MockOcrProvider(max_pages=20).extract_pdf_bytes(pdf_21, "long_21_pages.pdf")
    assert mock_res.page_count == 21
    assert mock_res.processed_pages == 20
    assert mock_res.truncated is True
    assert mock_res.confidence <= 0.70


async def test_gateway_vision_ocr_blank_and_partial_confidence() -> None:
    """Verify blank pages yield 0.0 confidence and partial readability stays below 0.85."""
    pdf_2 = _build_raster_pdf(2)
    scope = ProjectScope(
        tenant_id=uuid4(),
        project_id=uuid4(),
        user_id=uuid4(),
        permissions=frozenset({"worker:ingest"}),
    )

    blank_provider = GatewayVisionOcrProvider(
        gateway=_FakeOcrGateway(["", ""]),  # type: ignore[arg-type]
        render_dpi=72,
    )
    blank_res = await blank_provider.extract_pdf_bytes_async(
        pdf_2, "blank.pdf", scope=scope, request_id="ocr-blank"
    )
    assert blank_res.confidence == 0.0
    assert blank_res.text == ""

    comment_only_provider = GatewayVisionOcrProvider(
        gateway=_FakeOcrGateway(  # type: ignore[arg-type]
            [
                "<!-- Image (0, 298, 596, 596, 90)) -->",
                "<!-- Image (10, 10, 200, 200) -->",
            ]
        ),
        render_dpi=72,
    )
    comment_res = await comment_only_provider.extract_pdf_bytes_async(
        pdf_2, "comment_only.pdf", scope=scope, request_id="ocr-comment"
    )
    assert comment_res.confidence == 0.0

    partial_provider = GatewayVisionOcrProvider(
        gateway=_FakeOcrGateway(["识别内容足够长超过十五个可见字符的有效文本", ""]),  # type: ignore[arg-type]
        render_dpi=72,
    )
    partial_res = await partial_provider.extract_pdf_bytes_async(
        pdf_2, "partial.pdf", scope=scope, request_id="ocr-partial"
    )
    assert 0.50 < partial_res.confidence < 0.85


async def test_qwen_adapter_ocr_image_payload_and_redirect_block() -> None:
    """Verify OpenAICompatibleAdapter.ocr_image formats multimodal PNG payload & blocks 3xx."""
    captured: list[dict[str, Any]] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "qwen-vl-ocr",
                "choices": [{"message": {"content": "提取文本结果"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 24},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as client:
        adapter = QwenAdapter(
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-key",
            model_name="qwen-vl-ocr",
            endpoint_class="cloud_public",
            client=client,
        )
        call = ModelCall(
            scope=ProjectScope(uuid4(), uuid4(), uuid4(), frozenset()),
            request_id="ocr-adapter-1",
            call_seq=1,
            profile_id=QWEN_VL_OCR_PROFILE_ID,
            timeout_seconds=10.0,
        )
        gen = await adapter.ocr_image(call, b"\x89PNG\r\n\x1a\nFAKE", "Extract")
    assert gen.text == "提取文本结果"
    assert gen.input_tokens == 120
    assert gen.output_tokens == 24
    msg_content = captured[0]["messages"][0]["content"]
    assert msg_content[0]["type"] == "image_url"
    assert msg_content[0]["image_url"]["url"].startswith("data:image/png;base64,")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(302, headers={"Location": "https://127.0.0.1/evil"})
        ),
        follow_redirects=False,
    ) as redir_client:
        redir_adapter = QwenAdapter(
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-key",
            model_name="qwen-vl-ocr",
            endpoint_class="cloud_public",
            client=redir_client,
        )
        with pytest.raises(GatewayError) as exc_info:
            await redir_adapter.ocr_image(call, b"\x89PNG\r\n\x1a\nFAKE", "Extract")
        assert exc_info.value.code == "OUTBOUND_POLICY_DENIED"


def test_create_ocr_provider_gateway_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify create_ocr_provider requires gateway and returns GatewayVisionOcrProvider."""
    monkeypatch.delenv("QWEN_API_KEY", raising=False)
    fake_gw = _FakeOcrGateway([])

    s_no_key = Settings(
        _env_file=None,  # type: ignore[arg-type]
        ocr_enabled=True,
        ocr_provider="qwen_vl",
        qwen_api_key="",
    )
    assert create_ocr_provider(s_no_key, gateway=fake_gw) is None  # type: ignore[arg-type]

    s_with_key = Settings(
        _env_file=None,  # type: ignore[arg-type]
        ocr_enabled=True,
        ocr_provider="qwen_vl",
        qwen_api_key="sk-from-settings",
    )
    with pytest.raises(ValueError, match="ModelGatewayService is required"):
        create_ocr_provider(s_with_key, gateway=None)

    created = create_ocr_provider(s_with_key, gateway=fake_gw)  # type: ignore[arg-type]
    assert isinstance(created, GatewayVisionOcrProvider)
