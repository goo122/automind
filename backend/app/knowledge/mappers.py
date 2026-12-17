"""Row-mapping and cursor serialization helpers for knowledge base services."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.errors import AppError
from app.knowledge.schemas import (
    DocumentDetail,
    DocumentVersionSummary,
    IndexRebuildDetail,
    JobSummary,
    KnowledgeBaseDetail,
)


def _encode_cursor(created_at: datetime, row_id: UUID) -> str:
    payload = {"ts": created_at.isoformat(), "id": str(row_id)}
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


def _row_to_kb(r: Any) -> KnowledgeBaseDetail:
    return KnowledgeBaseDetail(
        id=UUID(str(r["id"])),
        tenant_id=UUID(str(r["tenant_id"])),
        project_id=UUID(str(r["project_id"])),
        name=str(r["name"]),
        description=str(r["description"]),
        status=str(r["status"]),
        active_generation_id=(
            UUID(str(r["active_generation_id"])) if r["active_generation_id"] else None
        ),
        revision=int(r["revision"]),
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _row_to_version(r: Any) -> DocumentVersionSummary:
    return DocumentVersionSummary(
        id=UUID(str(r["id"])),
        version_no=int(r["version_no"]),
        filename=str(r["filename"]),
        mime_type=str(r["mime_type"]),
        size_bytes=int(r["size_bytes"]),
        checksum_sha256=str(r["checksum_sha256"]),
        display_name=str(r["display_name"]),
        category=str(r["category"]),
        tags=list(r["tags"] or []),
        effective_from=r["effective_from"],
        effective_to=r["effective_to"],
        status=str(r["status"]),
        scan_status=str(r["scan_status"]),
        published_at=r["published_at"],
        superseded_at=r["superseded_at"],
        history_expires_at=r["history_expires_at"],
        created_at=r["created_at"],
    )


def _row_to_job(r: Any) -> JobSummary:
    return JobSummary(
        id=UUID(str(r["id"])),
        tenant_id=UUID(str(r["tenant_id"])),
        project_id=UUID(str(r["project_id"])),
        kb_id=UUID(str(r["kb_id"])),
        document_id=UUID(str(r["document_id"])),
        version_id=UUID(str(r["version_id"])),
        generation_id=UUID(str(r["generation_id"])),
        build_id=UUID(str(r["build_id"])),
        job_type=str(r["job_type"]),
        status=str(r["status"]),
        attempt=int(r["attempt"]),
        max_attempts=int(r["max_attempts"]),
        lease_epoch=int(r["lease_epoch"]),
        error_code=str(r["error_code"]) if r["error_code"] is not None else None,
        error_message=str(r["error_message"]) if r["error_message"] is not None else None,
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        finished_at=r["finished_at"],
    )


def _row_to_doc_base(
    r: Any,
    *,
    published_version: DocumentVersionSummary | None = None,
    desired_version: DocumentVersionSummary | None = None,
    latest_job: JobSummary | None = None,
) -> DocumentDetail:
    return DocumentDetail(
        id=UUID(str(r["id"])),
        tenant_id=UUID(str(r["tenant_id"])),
        project_id=UUID(str(r["project_id"])),
        kb_id=UUID(str(r["kb_id"])),
        title=str(r["title"]),
        status=str(r["status"]),
        revision=int(r["revision"]),
        latest_version_no=int(r["latest_version_no"]),
        published_version_id=(
            UUID(str(r["published_version_id"])) if r["published_version_id"] else None
        ),
        desired_version_id=(
            UUID(str(r["desired_version_id"])) if r["desired_version_id"] else None
        ),
        published_version=published_version,
        desired_version=desired_version,
        latest_job=latest_job,
        withdrawn_at=r["withdrawn_at"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _row_to_rebuild(r: Any) -> IndexRebuildDetail:
    return IndexRebuildDetail(
        id=UUID(str(r["id"])),
        tenant_id=UUID(str(r["tenant_id"])),
        project_id=UUID(str(r["project_id"])),
        kb_id=UUID(str(r["kb_id"])),
        source_generation_id=UUID(str(r["source_generation_id"])),
        target_generation_id=UUID(str(r["target_generation_id"])),
        action=str(r["action"]),
        status=str(r["status"]),
        total_docs=int(r["total_docs"]),
        built_docs=int(r["built_docs"]),
        error_code=str(r["error_code"]) if r["error_code"] is not None else None,
        error_message=str(r["error_message"]) if r["error_message"] is not None else None,
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        finished_at=r["finished_at"],
    )
