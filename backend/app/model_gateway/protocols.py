"""Unified model gateway protocols and internal exception hierarchy."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from app.access.scope import ProjectScope


@dataclass(frozen=True)
class ModelCall:
    """Explicit call envelope including call_seq for idempotent budget settlement."""

    scope: ProjectScope
    request_id: str
    call_seq: int
    profile_id: UUID
    timeout_seconds: float


@dataclass(frozen=True)
class ChatMessage:
    """Normalized chat message passed to providers."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class Generation:
    """Normalized generation output and optional token accounting."""

    text: str
    model_revision: str
    input_tokens: int | None
    output_tokens: int | None


class GatewayError(Exception):
    """Base error exposed by model adapters."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GatewayTimeoutError(GatewayError):
    """Raised when an adapter call exceeds its budget timeout."""

    def __init__(self, message: str = "Model provider request timed out") -> None:
        super().__init__("DEADLINE_EXCEEDED", message)


class GatewayRateLimitError(GatewayError):
    """Raised when upstream model provider enforces rate limiting."""

    def __init__(self, message: str = "Model provider rate limit exceeded") -> None:
        super().__init__("RATE_LIMITED", message)


class ChatModel(Protocol):
    """Chat completion model contract."""

    async def generate(
        self,
        call: ModelCall,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
    ) -> Generation: ...


class EmbeddingModel(Protocol):
    """Embedding model contract."""

    async def embed(
        self,
        call: ModelCall,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
    ) -> Sequence[Sequence[float]]: ...


class Reranker(Protocol):
    """Reranker contract returning sorted candidate indices."""

    async def rank(
        self,
        call: ModelCall,
        query: str,
        passages: Sequence[str],
    ) -> Sequence[int]: ...
