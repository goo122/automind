"""Short-transaction hard budget reservation/settlement and distributed concurrency slots."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError


@dataclass(frozen=True)
class BudgetReservation:
    """Reserved budget ledger handle released or settled outside transactions."""

    call_record_id: UUID
    reserved_tokens: int
    reserved_cost_micro: int


def estimate_call_upper_bound(
    *,
    input_texts: Sequence[str],
    max_output_tokens: int,
    input_cost_per_1k_micro: int,
    output_cost_per_1k_micro: int,
) -> tuple[int, int]:
    """Conservatively bound input + max output tokens and micro-cost before outbound call."""
    # Upper-bound CJK-heavy input conservatively (~1 char = 1 token + small framing overhead)
    input_chars = sum(len(t) for t in input_texts)
    est_in_tokens = max(1, input_chars + 64)
    est_total_tokens = est_in_tokens + max(0, max_output_tokens)
    est_cost_micro = (
        ((est_in_tokens + 999) // 1000) * input_cost_per_1k_micro
        + ((max(0, max_output_tokens) + 999) // 1000) * output_cost_per_1k_micro
    )
    return est_total_tokens, max(0, est_cost_micro)


def compute_actual_cost_micro(
    *,
    input_tokens: int,
    output_tokens: int,
    input_cost_per_1k_micro: int,
    output_cost_per_1k_micro: int,
) -> int:
    """Compute exact micro-cost for post-call budget settlement."""
    in_cost = ((max(0, input_tokens) + 999) // 1000) * input_cost_per_1k_micro
    out_cost = ((max(0, output_tokens) + 999) // 1000) * output_cost_per_1k_micro
    return in_cost + out_cost


class HardBudgetManager:
    """Manages atomic pre-call budget reservation and idempotent settlement/reconciliation."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def reserve(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        request_id: str,
        call_seq: int,
        profile_id: UUID,
        call_kind: str,
        reserve_tokens: int,
        reserve_cost_micro: int,
        hard_budget: bool,
        budget_date: date | None = None,
    ) -> BudgetReservation:
        """Reserve budget ceiling inside a short millisecond transaction."""
        target_date = budget_date or datetime.now(UTC).date()
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT allowed, call_record_id, reason
                        FROM public.app_reserve_tenant_budget(
                            :tenant_id, :project_id, :request_id, :call_seq,
                            :profile_id, :call_kind, :budget_date,
                            :reserve_tokens, :reserve_cost_micro, :hard_budget
                        )
                        """
                    ),
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "request_id": request_id,
                        "call_seq": call_seq,
                        "profile_id": profile_id,
                        "call_kind": call_kind,
                        "budget_date": target_date,
                        "reserve_tokens": reserve_tokens,
                        "reserve_cost_micro": reserve_cost_micro,
                        "hard_budget": hard_budget,
                    },
                )
            ).mappings().one()

        if not bool(row["allowed"]):
            raise AppError(
                status_code=429,
                code="QUOTA_EXCEEDED",
                message="Tenant daily model budget exceeded",
                details={"reason": str(row["reason"])},
            )
        return BudgetReservation(
            call_record_id=UUID(str(row["call_record_id"])),
            reserved_tokens=reserve_tokens,
            reserved_cost_micro=reserve_cost_micro,
        )

    async def settle(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        call_record_id: UUID,
        actual_tokens: int,
        actual_cost_micro: int,
        model_revision: str | None = None,
        latency_ms: int | None = None,
    ) -> bool:
        """Settle actual consumption and refund unused reservation idempotently."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            ok = (
                await uow.session.execute(
                    text(
                        """
                        SELECT public.app_settle_tenant_budget(
                            :call_record_id, :actual_tokens, :actual_cost_micro,
                            :model_revision, :latency_ms
                        )
                        """
                    ),
                    {
                        "call_record_id": call_record_id,
                        "actual_tokens": actual_tokens,
                        "actual_cost_micro": actual_cost_micro,
                        "model_revision": model_revision,
                        "latency_ms": latency_ms,
                    },
                )
            ).scalar_one()
        return bool(ok)

    async def release(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        call_record_id: UUID,
        error_code: str | None = None,
    ) -> bool:
        """Release reserved tokens/cost when a pre-completion deterministic failure occurs."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            ok = (
                await uow.session.execute(
                    text("SELECT public.app_release_tenant_budget(:call_record_id, :error_code)"),
                    {"call_record_id": call_record_id, "error_code": error_code},
                )
            ).scalar_one()
        return bool(ok)

    async def mark_unknown(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        call_record_id: UUID,
        error_code: str = "DEADLINE_EXCEEDED",
    ) -> bool:
        """Mark uncertain timeout call as unknown while retaining reservation until reconciled."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            ok = (
                await uow.session.execute(
                    text("SELECT public.app_mark_budget_unknown(:call_record_id, :error_code)"),
                    {"call_record_id": call_record_id, "error_code": error_code},
                )
            ).scalar_one()
        return bool(ok)

    async def reconcile_unknown(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        call_record_id: UUID,
        actual_tokens: int = 0,
        actual_cost_micro: int = 0,
    ) -> bool:
        """Reconcile an unknown reservation and refund unspent quota cleanly."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            ok = (
                await uow.session.execute(
                    text(
                        """
                        SELECT public.app_reconcile_budget_unknown(
                            :call_record_id, :actual_tokens, :actual_cost_micro
                        )
                        """
                    ),
                    {
                        "call_record_id": call_record_id,
                        "actual_tokens": actual_tokens,
                        "actual_cost_micro": actual_cost_micro,
                    },
                )
            ).scalar_one()
        return bool(ok)


class ConcurrencySlotManager:
    """Shared PostgreSQL lease-based concurrency limiter per tenant pool."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def acquire(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        pool_type: str,
        max_slots: int,
        holder_id: str,
        lease_seconds: int = 60,
    ) -> int:
        """Acquire a lease slot or raise HTTP 429 RATE_LIMITED."""
        # Retry only admission, before any budget reservation or provider call.
        delays = (0, 0.025, 0.05, 0.1, 0.2) if pool_type == "qa_online" else (0,)
        for delay in delays:
            if delay:
                await asyncio.sleep(delay)
            async with ScopedUnitOfWork(
                self._session_factory,
                tenant_id=tenant_id,
                project_id=project_id,
            ) as uow:
                slot_no = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT public.app_acquire_concurrency_slot(
                                :tenant_id, :pool_type, :max_slots, :holder_id, :lease_seconds
                            )
                            """
                        ),
                        {
                            "tenant_id": tenant_id,
                            "pool_type": pool_type,
                            "max_slots": max_slots,
                            "holder_id": holder_id,
                            "lease_seconds": lease_seconds,
                        },
                    )
                ).scalar_one_or_none()
            if slot_no is not None:
                return int(slot_no)
        raise AppError(
            status_code=429,
            code="RATE_LIMITED",
            message=f"Tenant concurrency limit reached for pool '{pool_type}'",
            details={"reason": "tenant_slots", "pool": pool_type},
            headers={"Retry-After": "1"},
        )

    async def release(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        pool_type: str,
        slot_no: int,
        holder_id: str,
    ) -> None:
        """Release acquired lease slot."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            await uow.session.execute(
                text(
                    """
                    SELECT public.app_release_concurrency_slot(
                        :tenant_id, :pool_type, :slot_no, :holder_id
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "pool_type": pool_type,
                    "slot_no": slot_no,
                    "holder_id": holder_id,
                },
            )
