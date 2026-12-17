"""Pluggable scanned-PDF OCR providers (mock offline, intranet HTTP, and Gateway Vision OCR)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse
from uuid import UUID

import pymupdf

from app.access.scope import ProjectScope
from app.core.config import Settings
from app.model_gateway.endpoint_policy import validate_endpoint_url
from app.model_gateway.gateway import QWEN_VL_OCR_PROFILE_ID, ModelGatewayService

_FENCE_RE = re.compile(r"^```(?:markdown|md|text)?\s*\n?([\s\S]*?)\n?```$", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_UNREADABLE_MARKERS = ("无法辨认", "图片空白", "模糊不清", "无文字", "空白页")

_VISION_OCR_PROMPT = (
    "请忠实识别并提取图片中的所有文字与表格内容，"
    "使用清晰的 Markdown 排版（表格请保留 Markdown 表格格式），"
    "不要编造或补充图片中不存在的内容；如果页面完全空白或完全无法辨认，请只返回空字符串。"
)


@dataclass(frozen=True)
class OcrResult:
    """Normalized OCR extraction result with confidence and page completeness."""

    text: str
    confidence: float
    page_count: int
    engine: str
    processed_pages: int | None = None
    truncated: bool = False

    @property
    def effective_processed_pages(self) -> int:
        """Return processed page count defaulting to page_count when unspecified."""
        return self.page_count if self.processed_pages is None else self.processed_pages


class OcrProvider(Protocol):
    """Protocol for synchronous scanned-PDF OCR adapters."""

    def extract_pdf_bytes(self, raw_bytes: bytes, filename: str) -> OcrResult:
        """Extract text and confidence score from scanned PDF bytes."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "OCR HTTP redirects are forbidden",
            headers,  # type: ignore[arg-type]
            None,
        )


class MockOcrProvider:
    """Deterministic offline OCR provider simulating high/low confidence & multi-page caps."""

    def __init__(
        self,
        *,
        low_confidence_markers: tuple[str, ...] = ("lowconf", "blur", "review"),
        max_pages: int = 20,
    ) -> None:
        self._markers = low_confidence_markers
        self._max_pages = max(1, max_pages)

    def extract_pdf_bytes(self, raw_bytes: bytes, filename: str) -> OcrResult:
        with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
            page_count = max(1, len(doc))
        processed_pages = min(page_count, self._max_pages)
        truncated = processed_pages < page_count
        low_name = filename.lower()
        is_low_conf = any(marker in low_name for marker in self._markers)
        if is_low_conf:
            confidence = 0.62
        elif truncated:
            confidence = round(min(0.70, 0.50 + 0.42 * (processed_pages / page_count)), 2)
        else:
            confidence = 0.94

        if is_low_conf:
            text = (
                f"# 扫描件 OCR 初稿（{filename}，低清晰度）\n\n"
                "车辆检测单（待人工核对）：\n"
                "- 车架号（疑似模糊）：LSVAM2026E9000102\n"
                "- 动力电池 SOH（待确认）：76.5%\n"
                "- 拍卖交割保证金标准：2600 元（请核对原件金额）\n"
            )
        else:
            text = (
                f"# 扫描件 OCR 识别文本（{filename}）\n\n"
                "## 一、交割与查验摘要\n"
                "经扫描件 OCR 识别确认：标的车辆已完成 168 项查定检测，"
                "过户登记证书与交强险保单齐全，买家成交后须按平台规范完成交割付款与电子转籍。\n"
            )
        if truncated:
            text = (
                f"> [OCR 截断提示] 原文档共 {page_count} 页，"
                f"当前仅识别前 {processed_pages} 页，已禁止自动发布并转入人工复核。\n\n"
                + text
            )
        return OcrResult(
            text=text,
            confidence=confidence,
            page_count=page_count,
            processed_pages=processed_pages,
            truncated=truncated,
            engine="mock_paddle_ocr_v1",
        )


class HttpPaddleOcrProvider:
    """Stdlib HTTP client calling an allowlisted intranet OCR service (redirects disabled)."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        timeout_seconds: float = 15.0,
        allowed_intranet_hosts: Sequence[str] = (),
    ) -> None:
        parsed = urlparse(endpoint_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("OCR endpoint URL must be a valid http/https URL")
        if allowed_intranet_hosts:
            validate_endpoint_url(
                endpoint_url,
                endpoint_class="intranet",
                allowed_intranet_hosts=allowed_intranet_hosts,
            )
        self._endpoint_url = endpoint_url
        self._timeout_seconds = timeout_seconds

    def extract_pdf_bytes(self, raw_bytes: bytes, filename: str) -> OcrResult:
        payload = json.dumps(
            {
                "filename": filename,
                "content_base64": base64.b64encode(raw_bytes).decode("ascii"),
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self._endpoint_url,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(req, timeout=self._timeout_seconds) as resp:
            raw_json = json.loads(resp.read().decode("utf-8"))
        text_out = str(raw_json.get("text") or "").strip()
        confidence = float(raw_json.get("confidence", 0.0))
        page_count = max(1, int(raw_json.get("page_count", 1)))
        processed_pages = max(
            0, min(page_count, int(raw_json.get("processed_pages", page_count)))
        )
        truncated = processed_pages < page_count
        if truncated:
            confidence = min(confidence, 0.70)
        engine = str(raw_json.get("engine") or "http_paddle_ocr")
        return OcrResult(
            text=text_out,
            confidence=max(0.0, min(1.0, confidence)),
            page_count=page_count,
            processed_pages=processed_pages,
            truncated=truncated,
            engine=engine,
        )


def _strip_outer_code_fence(text: str) -> str:
    cleaned = text.strip()
    m = _FENCE_RE.match(cleaned)
    return m.group(1).strip() if m else cleaned


def _visible_ocr_chars(text: str) -> str:
    without_comments = _HTML_COMMENT_RE.sub("", text)
    return re.sub(r"\s+", "", without_comments)


def _estimate_vision_ocr_confidence(
    page_texts: list[str],
    *,
    total_pages: int,
    processed_pages: int,
) -> float:
    combined = "\n".join(page_texts)
    visible = _visible_ocr_chars(combined)
    total_chars = len(visible)
    if total_chars < 15:
        return 0.0
    replacement_ratio = visible.count("\ufffd") / max(1, total_chars)
    if replacement_ratio > 0.05:
        return 0.55
    if total_chars < 60 and any(marker in visible for marker in _UNREADABLE_MARKERS):
        return 0.55

    readable_pages = sum(1 for t in page_texts if len(_visible_ocr_chars(t)) >= 15)
    if total_pages <= 0 or processed_pages <= 0 or readable_pages <= 0:
        return 0.0
    ratio = readable_pages / total_pages
    if readable_pages >= total_pages and processed_pages >= total_pages:
        return 0.92
    score = round(0.50 + 0.42 * ratio, 2)
    if processed_pages < total_pages:
        return min(score, 0.70)
    return min(score, 0.91)


def _render_pdf_pages_to_png(
    raw_bytes: bytes,
    *,
    max_pages: int,
    render_dpi: int,
) -> tuple[int, list[bytes]]:
    rendered: list[bytes] = []
    with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
        total_pages = max(1, len(doc))
        pages_to_process = min(total_pages, max_pages)
        for idx in range(pages_to_process):
            pix = doc[idx].get_pixmap(dpi=render_dpi, alpha=False)
            rendered.append(pix.tobytes("png"))
    return total_pages, rendered


class GatewayVisionOcrProvider:
    """Vision OCR client routed exclusively through ModelGatewayService."""

    def __init__(
        self,
        *,
        gateway: ModelGatewayService,
        profile_id: UUID = QWEN_VL_OCR_PROFILE_ID,
        max_pages: int = 20,
        render_dpi: int = 180,
        timeout_seconds: float = 45.0,
    ) -> None:
        self._gateway = gateway
        self._profile_id = profile_id
        self._max_pages = max(1, max_pages)
        self._render_dpi = max(72, render_dpi)
        self._timeout_seconds = timeout_seconds

    async def extract_pdf_bytes_async(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        scope: ProjectScope,
        request_id: str,
        data_class: str = "confidential",
    ) -> OcrResult:
        """Render pages to PNG and invoke ModelGatewayService.ocr_image with budget & audit."""
        _ = filename
        total_pages, rendered_pngs = await asyncio.to_thread(
            _render_pdf_pages_to_png,
            raw_bytes,
            max_pages=self._max_pages,
            render_dpi=self._render_dpi,
        )
        processed_pages = len(rendered_pngs)
        truncated = processed_pages < total_pages

        page_texts: list[str] = []
        last_revision = "vision-ocr"
        for idx, png_bytes in enumerate(rendered_pngs):
            gen = await self._gateway.ocr_image(
                scope=scope,
                profile_id=self._profile_id,
                request_id=request_id,
                call_seq=100 + idx,
                image_png_bytes=png_bytes,
                prompt=_VISION_OCR_PROMPT,
                data_class=data_class,
                timeout_seconds=self._timeout_seconds,
            )
            last_revision = gen.model_revision
            page_texts.append(_strip_outer_code_fence(gen.text))

        if processed_pages <= 1:
            combined_text = page_texts[0].strip() if page_texts else ""
        else:
            sections: list[str] = []
            for idx, txt in enumerate(page_texts):
                cleaned = txt.strip()
                if cleaned:
                    sections.append(f"## 第 {idx + 1} 页\n\n{cleaned}")
            combined_text = "\n\n".join(sections)

        if truncated:
            warning = (
                f"> [OCR 截断提示] 原文档共 {total_pages} 页，"
                f"当前仅识别前 {processed_pages} 页，已禁止自动发布并转入人工复核。\n\n"
            )
            combined_text = warning + combined_text

        confidence = _estimate_vision_ocr_confidence(
            page_texts,
            total_pages=total_pages,
            processed_pages=processed_pages,
        )
        return OcrResult(
            text=combined_text,
            confidence=confidence,
            page_count=total_pages,
            processed_pages=processed_pages,
            truncated=truncated,
            engine=f"gateway_vision:{last_revision}",
        )

    def extract_pdf_bytes(self, raw_bytes: bytes, filename: str) -> OcrResult:
        """Disallow un-scoped synchronous invocation so gateway enforcement cannot be bypassed."""
        _ = (raw_bytes, filename)
        raise RuntimeError(
            "GatewayVisionOcrProvider requires extract_pdf_bytes_async(scope=..., request_id=...)"
        )


def create_ocr_provider(
    settings: Settings,
    *,
    gateway: ModelGatewayService | None = None,
) -> OcrProvider | GatewayVisionOcrProvider | None:
    """Instantiate configured OCR provider, or None when OCR is disabled."""
    if not settings.ocr_enabled or settings.ocr_provider == "disabled":
        return None
    if settings.ocr_provider == "mock":
        return MockOcrProvider(max_pages=settings.ocr_max_pages)
    if settings.ocr_provider == "http_paddle":
        return HttpPaddleOcrProvider(
            endpoint_url=settings.ocr_endpoint_url,
            timeout_seconds=settings.ocr_timeout_seconds,
            allowed_intranet_hosts=settings.allowed_intranet_model_hosts,
        )
    if settings.ocr_provider == "qwen_vl":
        if gateway is None:
            raise ValueError("ModelGatewayService is required when OCR_PROVIDER=qwen_vl")
        api_key = os.environ.get("QWEN_API_KEY", "").strip() or settings.qwen_api_key.strip()
        if not api_key:
            return None
        return GatewayVisionOcrProvider(
            gateway=gateway,
            profile_id=QWEN_VL_OCR_PROFILE_ID,
            max_pages=settings.ocr_max_pages,
            render_dpi=settings.ocr_render_dpi,
            timeout_seconds=settings.ocr_timeout_seconds,
        )
    return None
