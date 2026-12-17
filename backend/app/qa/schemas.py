"""Pydantic request and response schemas for grounded QA and private conversations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

AnswerMode = Literal["strict_kb", "hybrid"]
AnswerSource = Literal["kb", "kb_catalog", "assistant_guide", "general_knowledge", "refusal"]


class QueryFiltersInput(BaseModel):
    """Metadata filters evaluated against published document version snapshots."""

    category: str | None = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list, max_length=20)
    effective_at: datetime | None = None
    include_expired: bool = False


class QueryBody(BaseModel):
    """Grounded knowledge base question request."""

    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None
    filters: QueryFiltersInput = Field(default_factory=QueryFiltersInput)
    top_k: int = Field(default=5, ge=1, le=10)
    answer_mode: AnswerMode = "strict_kb"


class CitationItem(BaseModel):
    """Auditable citation referencing an immutable published or history document chunk."""

    citation_label: str
    document_id: UUID
    version_id: UUID
    chunk_id: UUID | None
    version_no: int
    display_name: str
    category: str
    tags: list[str]
    effective_from: datetime | None
    effective_to: datetime | None
    section_path: str
    page_start: int | None
    page_end: int | None
    excerpt: str | None
    source_state: Literal["active", "superseded", "withdrawn", "expired"]


class QueryData(BaseModel):
    """Verified QA answer payload with mandatory citations or refusal status."""

    conversation_id: UUID
    message_id: UUID
    status: Literal["active", "insufficient_evidence", "source_withdrawn"]
    answer: str | None
    citations: list[CitationItem]
    degraded_mode: str | None = None
    model_revision: str | None = None
    answer_source: AnswerSource = "kb"
    prompt_version: str
    retrieval_config_hash: str


class ConversationSummary(BaseModel):
    """Owner-private conversation summary."""

    id: UUID
    kb_id: UUID
    session_type: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageItem(BaseModel):
    """Conversation message hiding content/citations automatically if source_withdrawn."""

    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    status: Literal["active", "insufficient_evidence", "source_withdrawn"]
    content: str | None
    citations: list[CitationItem]
    degraded_mode: str | None = None
    model_revision: str | None = None
    answer_source: AnswerSource = "kb"
    created_at: datetime
