"""Pydantic schemas for M8.2 automotive business Text2SQL analytics."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AnalyticsViewSpec(BaseModel):
    """Schema metadata for a whitelisted security-invoker analytics view."""

    view_name: str
    title: str
    description: str
    columns: list[str]


class AnalyticsCatalogData(BaseModel):
    """Available analytics views and starter business questions."""

    views: list[AnalyticsViewSpec]
    starter_questions: list[str]


class Text2SqlRequest(BaseModel):
    """Natural language business analytics question request."""

    question: str = Field(min_length=2, max_length=1000)
    max_rows: int = Field(default=50, ge=1, le=200)


class Text2SqlResult(BaseModel):
    """Validated read-only Text2SQL generation and query execution result."""

    status: Literal["succeeded", "rejected"]
    question: str
    sql: str | None = None
    explanation: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    model_revision: str | None = None
    execution_ms: int = 0


class AuctionWeekTotals(BaseModel):
    week_end: str
    completed: int
    unsold: int
    cancelled: int


class AnalyticsOverviewData(BaseModel):
    """Fixed read-only KPI overview aggregated from analytics views."""

    total_deals: int = 0
    completed_deals: int = 0
    deal_completion_rate: float = 0.0
    avg_final_price_yuan: float | None = None
    avg_delivery_days: float | None = None
    in_stock_vehicles: int = 0
    aging_vehicles_30d: int = 0
    open_warranty_claims: int = 0
    unsold_deals: int = 0
    cancelled_deals: int = 0
    weekly_deals: list[AuctionWeekTotals] = Field(default_factory=list)
