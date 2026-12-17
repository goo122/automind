"""Pydantic schemas for M8.3 enterprise automotive agent and approval queue."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.analytics.disposition import ActiveVehicleStatus, ComparableSales, VehicleVin


class ToolSpec(BaseModel):
    """Registered enterprise agent tool specification."""

    name: str
    title: str
    description: str
    risk_level: Literal["read", "write"]
    required_permission: str
    approval_permission: str | None = None
    parameters_hint: dict[str, str]
    output_hint: str
    depends_on: list[str] = Field(default_factory=list)


class AgentRunRequest(BaseModel):
    """Natural-language instruction submitted to the controlled enterprise agent."""

    instruction: str = Field(min_length=2, max_length=1500)


class AgentRunResponse(BaseModel):
    """Agent execution result or queued human approval reference."""

    status: Literal["executed", "pending_approval", "rejected"]
    tool_name: str | None = None
    risk_level: Literal["read", "write"] | None = None
    summary: str
    answer: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_data: dict[str, Any] | None = None
    approval_id: UUID | None = None
    model_revision: str | None = None


class DispositionPolicyReference(BaseModel):
    document_id: UUID
    version_id: UUID
    chunk_id: UUID


class DispositionPolicyEvidence(DispositionPolicyReference):
    display_name: str
    version_no: int


class PriceAdjustmentRequest(BaseModel):
    evidence_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    vin: VehicleVin
    expected_status: ActiveVehicleStatus
    expected_reserve_price_yuan: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    new_reserve_price_yuan: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    policy_reference: DispositionPolicyReference | None = None

    @model_validator(mode="after")
    def check_price_change(self) -> PriceAdjustmentRequest:
        if self.new_reserve_price_yuan == self.expected_reserve_price_yuan:
            raise ValueError("The requested price must differ from the current reserve price")
        return self


class ApprovalSubmission(BaseModel):
    approval_id: UUID
    status: Literal["pending_approval", "approved_executed", "rejected", "failed", "expired"]
    expires_at: datetime


class PriceAdjustmentSubmission(ApprovalSubmission):
    """Receipt for a queued price adjustment."""


class DispositionReviewEvidence(BaseModel):
    batch_ref: str
    business_date: date
    window_start: date
    retrieved_at: datetime
    inventory_days: int
    unsold_count: int | None
    comparables: ComparableSales
    policy: DispositionPolicyEvidence | None = None


class ApprovalReviewSummary(BaseModel):
    """Structured comparison, requester/vehicle context, and risk hints for human reviewers."""

    vin: str | None = None
    vehicle_label: str | None = None
    previous_reserve_price_yuan: float | None = None
    new_reserve_price_yuan: float | None = None
    price_delta_yuan: float | None = None
    price_change_pct: float | None = None
    current_reserve_price_yuan: float | None = None
    current_vehicle_status: str | None = None
    estimated_cost_yuan: float | None = None
    priority: str | None = None
    reason_or_description: str | None = None
    state_drifted: bool = False
    risk_level_tag: Literal["normal", "elevated", "high"] = "normal"
    risk_hints: list[str] = Field(default_factory=list)


class ApprovalItem(BaseModel):
    """Human approval queue item for write / side-effect agent tool calls."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    requester_user_id: UUID
    requester_username: str | None = None
    requester_email: str | None = None
    tool_name: str
    risk_level: Literal["read", "write"]
    arguments: dict[str, Any]
    precondition: dict[str, Any] = Field(default_factory=dict)
    summary: str
    status: Literal["pending_approval", "approved_executed", "rejected", "failed", "expired"]
    approver_user_id: UUID | None = None
    approver_username: str | None = None
    approver_email: str | None = None
    decision_note: str | None = None
    execution_result: dict[str, Any] | None = None
    review_summary: ApprovalReviewSummary | None = None
    disposition_evidence: DispositionReviewEvidence | None = None
    created_at: datetime
    decided_at: datetime | None = None
    expires_at: datetime | None = None


class ApprovalDecisionRequest(BaseModel):
    """Approve & execute atomically, or reject a pending write tool request."""

    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


WorkOrderIssue = Literal[
    "battery_check", "structural_recheck", "reconditioning", "warranty_repair", "general_inspection"
]


class WorkOrderRequest(BaseModel):
    vin: VehicleVin
    issue_type: WorkOrderIssue
    priority: Literal["low", "normal", "high", "urgent"]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5,
                                                  max_length=500)]
    estimated_cost_yuan: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class WorkOrderItem(BaseModel):
    """After-sales automotive work order created upon human approval."""

    id: UUID
    order_no: str
    vin: str
    issue_type: str
    priority: Literal["low", "normal", "high", "urgent"]
    description: str
    estimated_cost_yuan: float
    status: Literal["open", "in_progress", "closed"]
    created_by: UUID
    approval_id: UUID | None = None
    created_at: datetime
