"""Dual-branch audit query service enforcing RLS audit_scope separation."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.audit.schemas import AuditEventItem
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.schemas import Page


def _encode_cursor(created_at: datetime, event_id: UUID) -> str:
    payload = {"ts": created_at.isoformat(), "id": str(event_id)}
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        data = json.loads(raw)
        return datetime.fromisoformat(str(data["ts"])), UUID(str(data["id"]))
    except Exception as exc:  # noqa: BLE001
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Invalid pagination cursor",
        ) from exc


class AuditQueryService:
    """Service querying tenant-branch and project-branch audit events."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_tenant_events(
        self,
        *,
        actor_id: UUID,
        tenant_id: UUID,
        action_filter: str | None,
        since: datetime | None,
        until: datetime | None,
        cursor: str | None,
        page_size: int,
        request_id: str,
    ) -> Page[AuditEventItem]:
        """List tenant-level audit events (project_id IS NULL), logging audit read."""
        return await self._list_events(
            actor_id=actor_id,
            tenant_id=tenant_id,
            project_id=None,
            audit_scope="tenant",
            action_filter=action_filter,
            since=since,
            until=until,
            cursor=cursor,
            page_size=page_size,
            request_id=request_id,
        )

    async def list_project_events(
        self,
        *,
        actor_id: UUID,
        tenant_id: UUID,
        project_id: UUID,
        action_filter: str | None,
        since: datetime | None,
        until: datetime | None,
        cursor: str | None,
        page_size: int,
        request_id: str,
    ) -> Page[AuditEventItem]:
        """List project-level audit events (exact project_id), logging audit read."""
        return await self._list_events(
            actor_id=actor_id,
            tenant_id=tenant_id,
            project_id=project_id,
            audit_scope="project",
            action_filter=action_filter,
            since=since,
            until=until,
            cursor=cursor,
            page_size=page_size,
            request_id=request_id,
        )

    async def _list_events(
        self,
        *,
        actor_id: UUID,
        tenant_id: UUID,
        project_id: UUID | None,
        audit_scope: str,
        action_filter: str | None,
        since: datetime | None,
        until: datetime | None,
        cursor: str | None,
        page_size: int,
        request_id: str,
    ) -> Page[AuditEventItem]:
        cursor_ts: datetime | None = None
        cursor_id: UUID | None = None
        if cursor is not None:
            cursor_ts, cursor_id = _decode_cursor(cursor)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=actor_id,
            tenant_id=tenant_id,
            project_id=project_id,
            audit_scope=audit_scope,
            tenant_audit_allowed=(audit_scope == "tenant"),
            project_audit_allowed=(audit_scope == "project"),
        ) as uow:
            clauses = ["1 = 1"]
            params: dict[str, Any] = {"limit_plus_one": page_size + 1}
            if action_filter is not None:
                clauses.append("action = :action")
                params["action"] = action_filter
            if since is not None:
                clauses.append("created_at >= :since")
                params["since"] = since
            if until is not None:
                clauses.append("created_at <= :until")
                params["until"] = until
            if cursor_ts is not None and cursor_id is not None:
                clauses.append("(created_at, id) < (:cursor_ts, :cursor_id)")
                params["cursor_ts"] = cursor_ts
                params["cursor_id"] = cursor_id
            where_sql = " AND ".join(clauses)
            rows = (
                await uow.session.execute(
                    text(
                        f"""
                        SELECT id, tenant_id, project_id, actor_id, action,
                               resource_type, resource_id, result, request_id,
                               metadata_json, created_at
                        FROM public.audit_events
                        WHERE {where_sql}
                        ORDER BY created_at DESC, id DESC
                        LIMIT :limit_plus_one
                        """
                    ),
                    params,
                )
            ).mappings().all()

            await uow.session.execute(
                text(
                    "SELECT public.app_record_security_event("
                    ":tid, :pid, :aid, :act, 'audit_log', NULL, 'succeeded', :rid, '{}'::jsonb)"
                ),
                {
                    "tid": tenant_id,
                    "pid": project_id,
                    "aid": actor_id,
                    "act": f"audit.{audit_scope}_viewed",
                    "rid": request_id,
                },
            )

        has_more = len(rows) > page_size
        page_rows = rows[:page_size]
        items: list[AuditEventItem] = []
        for r in page_rows:
            meta: dict[str, Any] = dict(r["metadata_json"]) if r["metadata_json"] else {}
            items.append(
                AuditEventItem(
                    id=UUID(str(r["id"])),
                    tenant_id=UUID(str(r["tenant_id"])) if r["tenant_id"] else None,
                    project_id=UUID(str(r["project_id"])) if r["project_id"] else None,
                    actor_id=UUID(str(r["actor_id"])) if r["actor_id"] else None,
                    action=str(r["action"]),
                    resource_type=str(r["resource_type"]),
                    resource_id=UUID(str(r["resource_id"])) if r["resource_id"] else None,
                    result=str(r["result"]),
                    request_id=str(r["request_id"]),
                    metadata=meta,
                    created_at=r["created_at"],
                )
            )
        next_cursor = (
            _encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
        )
        return Page(items=items, next_cursor=next_cursor)
