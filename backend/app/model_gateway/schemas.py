"""Pydantic schemas for model governance, project AI settings, probes, and usage."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

DataClass = Literal["public", "internal", "confidential"]


class ModelProfileSummary(BaseModel):
    """Tenant-granted model profile metadata (no raw secrets)."""

    id: UUID
    name: str
    provider: str
    model_revision: str
    model_type: str
    endpoint_class: str
    embedding_dimension: int | None
    embedding_space_id: UUID | None
    supports_hard_budget: bool
    data_region: str
    max_allowed_data_class: DataClass
    tenant_allowed_data_class: DataClass | None = None
    enabled: bool


class ProjectAiSettingsDetail(BaseModel):
    """Project AI configuration bound to tenant-approved model profiles."""

    tenant_id: UUID
    project_id: UUID
    chat_profile_id: UUID
    embedding_profile_id: UUID
    reranker_profile_id: UUID | None
    max_data_class: DataClass
    hard_budget_enabled: bool
    revision: int
    updated_at: datetime


class UpdateProjectAiSettingsRequest(BaseModel):
    """Optimistically locked project AI configuration update payload."""

    chat_profile_id: UUID
    embedding_profile_id: UUID
    reranker_profile_id: UUID | None = None
    max_data_class: DataClass = "confidential"
    hard_budget_enabled: bool = True


class ModelProbeResult(BaseModel):
    """Synthetic platform-admin probe execution summary."""

    profile_id: UUID
    model_type: str
    provider: str
    model_revision: str
    ok: bool
    latency_ms: int
    detail: str


class TenantUsageSummary(BaseModel):
    """Aggregated daily token/cost reservation and consumption summary for a tenant."""

    tenant_id: UUID
    budget_date: date
    limit_tokens: int | None
    reserved_tokens: int
    spent_tokens: int
    limit_cost_micro: int | None
    reserved_cost_micro: int
    spent_cost_micro: int
    total_calls: int = Field(ge=0)
    unknown_calls: int = Field(ge=0)
