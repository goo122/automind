"""HTTP model provider adapters with SSRF validation and disabled redirects."""

from __future__ import annotations

import base64
import time
from collections.abc import Sequence
from typing import Any, Literal

import httpx

from app.model_gateway.endpoint_policy import validate_endpoint_url
from app.model_gateway.gateway import register_http_adapter_builder
from app.model_gateway.protocols import (
    ChatMessage,
    GatewayError,
    GatewayRateLimitError,
    GatewayTimeoutError,
    Generation,
    ModelCall,
)


class OpenAICompatibleAdapter:
    """HTTP adapter for OpenAI-compatible, DeepSeek, and Qwen endpoints (redirects disabled)."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_name: str,
        endpoint_class: str = "cloud_public",
        allowed_intranet_hosts: Sequence[str] = (),
        allowed_public_domains: Sequence[str] | None = None,
        allow_proxy_fake_ip: bool = False,
        client: httpx.AsyncClient | None = None,
        embedding_dimension: int | None = None,
    ) -> None:
        self._base_url = validate_endpoint_url(
            base_url,
            endpoint_class=endpoint_class,
            allowed_intranet_hosts=allowed_intranet_hosts,
            allowed_public_domains=allowed_public_domains,
            resolve_dns=(client is None),
            allow_proxy_fake_ip=allow_proxy_fake_ip,
        )
        self._api_key = api_key
        self._model_name = model_name
        self._external_client = client
        self._embedding_dimension = embedding_dimension

    def _headers(self, call: ModelCall) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "X-Request-ID": call.request_id,
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        call: ModelCall,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        if self._external_client is not None:
            resp = await self._send_request(self._external_client, url, payload, call)
        else:
            async with httpx.AsyncClient(
                follow_redirects=False,
                timeout=httpx.Timeout(call.timeout_seconds),
            ) as client:
                resp = await self._send_request(client, url, payload, call)

        if 300 <= resp.status_code < 400:
            raise GatewayError("OUTBOUND_POLICY_DENIED", "HTTP redirects are forbidden")
        if resp.status_code in (401, 403):
            raise GatewayError("INVALID_PROVIDER_CREDENTIALS", f"Provider HTTP {resp.status_code}")
        if resp.status_code == 429:
            raise GatewayRateLimitError("Model provider returned HTTP 429")
        if resp.status_code >= 500:
            raise GatewayError("DEPENDENCY_UNAVAILABLE", f"Provider HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise GatewayError("INVALID_PROVIDER_REQUEST", f"Provider HTTP {resp.status_code}")
        data: dict[str, Any] = resp.json()
        return data

    async def _send_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        call: ModelCall,
    ) -> httpx.Response:
        try:
            return await client.post(
                url,
                json=payload,
                headers=self._headers(call),
                timeout=call.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise GatewayTimeoutError("Upstream model request timed out") from exc
        except httpx.HTTPError as exc:
            raise GatewayError("DEPENDENCY_UNAVAILABLE", f"Transport error: {exc}") from exc

    async def _generate_payload(
        self,
        call: ModelCall,
        payload: dict[str, Any],
    ) -> Generation:
        """Post chat completion payload and normalize text and token accounting."""
        data = await self._post_json("/chat/completions", payload, call)
        choices = data.get("choices") or []
        content = str(choices[0]["message"]["content"]) if choices else ""
        usage = data.get("usage") or {}
        return Generation(
            text=content,
            model_revision=str(data.get("model") or self._model_name),
            input_tokens=int(usage["prompt_tokens"]) if "prompt_tokens" in usage else None,
            output_tokens=(
                int(usage["completion_tokens"]) if "completion_tokens" in usage else None
            ),
        )

    async def generate(
        self,
        call: ModelCall,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
    ) -> Generation:
        """Invoke /chat/completions and normalize text and token accounting."""
        return await self._generate_payload(
            call,
            {
                "model": self._model_name,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "max_tokens": max_output_tokens,
                "temperature": 0.0,
            },
        )

    async def ocr_image(
        self,
        call: ModelCall,
        image_png_bytes: bytes,
        prompt: str,
        max_output_tokens: int = 4096,
    ) -> Generation:
        """Invoke /chat/completions with base64 PNG image payload for Vision OCR."""
        b64_img = base64.b64encode(image_png_bytes).decode("ascii")
        return await self._generate_payload(
            call,
            {
                "model": self._model_name,
                "temperature": 0.0,
                "max_tokens": max_output_tokens,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64_img}"},
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
            },
        )

    async def embed(
        self,
        call: ModelCall,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
    ) -> Sequence[Sequence[float]]:
        """Invoke /embeddings and return ordered float vectors."""
        _ = purpose
        data = await self._post_json(
            "/embeddings",
            {"model": self._model_name, "input": list(texts)},
            call,
        )
        items = sorted(data.get("data") or [], key=lambda d: int(d.get("index", 0)))
        return [[float(x) for x in item["embedding"]] for item in items]

    async def rank(
        self,
        call: ModelCall,
        query: str,
        passages: Sequence[str],
    ) -> Sequence[int]:
        """Invoke /rerank endpoint and return descending relevance indices."""
        data = await self._post_json(
            "/rerank",
            {"model": self._model_name, "query": query, "documents": list(passages)},
            call,
        )
        results = sorted(
            data.get("results") or [],
            key=lambda r: float(r.get("relevance_score", 0.0)),
            reverse=True,
        )
        return [int(r["index"]) for r in results]


class DeepSeekAdapter(OpenAICompatibleAdapter):
    """DeepSeek API adapter using OpenAI-compatible endpoints and JSON mode when prompted."""

    async def generate(
        self,
        call: ModelCall,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
    ) -> Generation:
        """Invoke DeepSeek /chat/completions enabling json_object format when prompted."""
        # Existing project profiles use the retired non-thinking chat model name.
        legacy_chat = self._model_name == "deepseek-chat"
        payload: dict[str, Any] = {
            "model": "deepseek-flash" if legacy_chat else self._model_name,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": max_output_tokens,
            "temperature": 0.0,
        }
        if legacy_chat:
            payload["thinking"] = {"type": "disabled"}
        if any("json" in m.content.lower() for m in messages):
            payload["response_format"] = {"type": "json_object"}
        return await self._generate_payload(call, payload)


_DASHSCOPE_EMBED_BATCH_SIZE = 10


class QwenAdapter(OpenAICompatibleAdapter):
    """DashScope Qwen API adapter using OpenAI-compatible endpoints with batching."""

    async def embed(
        self,
        call: ModelCall,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
    ) -> Sequence[Sequence[float]]:
        """Invoke DashScope /embeddings in batches of up to 10 texts (text-embedding-v3 limit)."""
        _ = purpose
        if not texts:
            return []

        normalized = [t if t.strip() else " " for t in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(normalized), _DASHSCOPE_EMBED_BATCH_SIZE):
            batch = normalized[start : start + _DASHSCOPE_EMBED_BATCH_SIZE]
            payload: dict[str, Any] = {
                "model": self._model_name,
                "input": batch,
                "encoding_format": "float",
            }
            if self._embedding_dimension is not None:
                payload["dimensions"] = self._embedding_dimension
            data = await self._post_json("/embeddings", payload, call)
            items = sorted(data.get("data") or [], key=lambda d: int(d.get("index", 0)))
            vectors.extend([float(x) for x in item["embedding"]] for item in items)
        return vectors


class OllamaAdapter(OpenAICompatibleAdapter):
    """Local/intranet Ollama adapter with explicit /api/chat and /api/embeddings mapping."""

    async def generate(
        self,
        call: ModelCall,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
    ) -> Generation:
        """Invoke Ollama /api/chat without HTTP redirects."""
        started = time.monotonic()
        data = await self._post_json(
            "/api/chat",
            {
                "model": self._model_name,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "stream": False,
                "options": {"num_predict": max_output_tokens, "temperature": 0.0},
            },
            call,
        )
        _ = started
        msg = data.get("message") or {}
        return Generation(
            text=str(msg.get("content", "")),
            model_revision=str(data.get("model") or self._model_name),
            input_tokens=int(data["prompt_eval_count"]) if "prompt_eval_count" in data else None,
            output_tokens=int(data["eval_count"]) if "eval_count" in data else None,
        )

    async def embed(
        self,
        call: ModelCall,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
    ) -> Sequence[Sequence[float]]:
        """Invoke Ollama /api/embed (batch) for document or query strings."""
        _ = purpose
        data = await self._post_json(
            "/api/embed",
            {"model": self._model_name, "input": list(texts)},
            call,
        )
        vectors = data.get("embeddings") or []
        return [[float(x) for x in vec] for vec in vectors]


def build_http_adapter(
    *,
    provider: str,
    base_url: str,
    api_key: str,
    model_name: str,
    endpoint_class: str,
    allowed_intranet_hosts: Sequence[str],
    allowed_public_domains: Sequence[str] | None = None,
    allow_proxy_fake_ip: bool = False,
    embedding_dimension: int | None = None,
) -> Any:
    """Instantiate configured HTTP adapter for non-fake providers."""
    if provider == "deepseek":
        return DeepSeekAdapter(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            endpoint_class=endpoint_class,
            allowed_intranet_hosts=allowed_intranet_hosts,
            allowed_public_domains=allowed_public_domains,
            allow_proxy_fake_ip=allow_proxy_fake_ip,
            embedding_dimension=embedding_dimension,
        )
    if provider == "qwen":
        return QwenAdapter(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            endpoint_class=endpoint_class,
            allowed_intranet_hosts=allowed_intranet_hosts,
            allowed_public_domains=allowed_public_domains,
            allow_proxy_fake_ip=allow_proxy_fake_ip,
            embedding_dimension=embedding_dimension,
        )
    if provider == "ollama":
        return OllamaAdapter(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            endpoint_class=endpoint_class,
            allowed_intranet_hosts=allowed_intranet_hosts,
            allowed_public_domains=allowed_public_domains,
            allow_proxy_fake_ip=allow_proxy_fake_ip,
            embedding_dimension=embedding_dimension,
        )
    return OpenAICompatibleAdapter(
        base_url=base_url,
        api_key=api_key,
        model_name=model_name,
        endpoint_class=endpoint_class,
        allowed_intranet_hosts=allowed_intranet_hosts,
        allowed_public_domains=allowed_public_domains,
        allow_proxy_fake_ip=allow_proxy_fake_ip,
        embedding_dimension=embedding_dimension,
    )


def register_adapters() -> None:
    """Register HTTP adapters with ModelGatewayService without introducing httpx import cycles."""
    register_http_adapter_builder(build_http_adapter)


register_adapters()
