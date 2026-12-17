"""Three-scope idempotency record helper storing resource references only."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError

ScopeLevel = Literal["platform", "tenant", "project"]


@dataclass(frozen=True)
class IdempotencyHit:
    """Matched prior idempotency record pointing to the created resource reference."""

    status_code: int
    resource_ref_type: str
    resource_ref_id: UUID


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 fingerprint of normalized request inputs."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def acquire_idempotency_slot(
    session: AsyncSession,
    *,
    scope_level: ScopeLevel,
    tenant_id: UUID | None,
    project_id: UUID | None,
    actor_id: UUID,
    operation: str,
    resource_key: str,
    idempotency_key: str,
    request_hash: str,
) -> tuple[UUID | None, IdempotencyHit | None]:
    """Reserve a processing idempotency record or return completed resource reference."""
    if not idempotency_key.strip():
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Idempotency-Key header must not be empty",
        )

    record_id = uuid4()
    expires_at = datetime.now(UTC) + timedelta(hours=24)

    try:
        async with session.begin_nested():
            await session.execute(
                text(
                    """
                    INSERT INTO public.idempotency_records (
                        id, scope_level, tenant_id, project_id, actor_id,
                        operation, resource_key, idempotency_key,
                        request_hash, state, expires_at
                    ) VALUES (
                        :id, :scope_level, :tenant_id, :project_id, :actor_id,
                        :operation, :resource_key, :idempotency_key,
                        :request_hash, 'processing', :expires_at
                    )
                    """
                ),
                {
                    "id": record_id,
                    "scope_level": scope_level,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor_id": actor_id,
                    "operation": operation,
                    "resource_key": resource_key,
                    "idempotency_key": idempotency_key,
                    "request_hash": request_hash,
                    "expires_at": expires_at,
                },
            )
        return record_id, None
    except IntegrityError:
        row = (
            await session.execute(
                text(
                    """
                    SELECT request_hash, state, status_code, resource_ref_type, resource_ref_id
                    FROM public.idempotency_records
                    WHERE scope_level = :scope_level
                      AND tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND project_id IS NOT DISTINCT FROM :project_id
                      AND actor_id = :actor_id
                      AND operation = :operation
                      AND resource_key = :resource_key
                      AND idempotency_key = :idempotency_key
                    """
                ),
                {
                    "scope_level": scope_level,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor_id": actor_id,
                    "operation": operation,
                    "resource_key": resource_key,
                    "idempotency_key": idempotency_key,
                },
            )
        ).mappings().first()
        if row is None:
            raise
        if row["request_hash"] != request_hash:
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_CONFLICT",
                message="Idempotency-Key reused with different request parameters",
            ) from None
        if row["state"] != "completed":
            raise AppError(
                status_code=409,
                code="REQUEST_IN_PROGRESS",
                message="A request with this Idempotency-Key is currently in progress",
            ) from None
        return None, IdempotencyHit(
            status_code=int(row["status_code"]),
            resource_ref_type=str(row["resource_ref_type"]),
            resource_ref_id=UUID(str(row["resource_ref_id"])),
        )


async def complete_idempotency_slot(
    session: AsyncSession,
    *,
    record_id: UUID,
    status_code: int,
    resource_ref_type: str,
    resource_ref_id: UUID,
) -> None:
    """Mark idempotency slot completed with created resource reference."""
    await session.execute(
        text(
            """
            UPDATE public.idempotency_records
            SET state = 'completed',
                status_code = :status_code,
                resource_ref_type = :resource_ref_type,
                resource_ref_id = :resource_ref_id
            WHERE id = :record_id
            """
        ),
        {
            "record_id": record_id,
            "status_code": status_code,
            "resource_ref_type": resource_ref_type,
            "resource_ref_id": resource_ref_id,
        },
    )
