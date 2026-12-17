"""Asynchronous permanent S3 object-version and chunk purge worker."""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from botocore.exceptions import ClientError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import ScopedUnitOfWork
from app.core.logging import get_logger
from app.core.storage import ObjectStorage

logger = get_logger(__name__)


@dataclass(frozen=True)
class ClaimedPurgeTask:
    """Purge task claimed via public.app_claim_next_purge_task."""

    task_id: UUID
    tenant_id: UUID
    project_id: UUID
    document_id: UUID
    version_id: UUID | None
    storage_key: str
    storage_version_id: str
    attempt: int


def _is_not_found_s3_error(exc: ClientError) -> bool:
    err = exc.response.get("Error", {})
    code = str(err.get("Code", ""))
    status_code = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))
    return status_code == 404 or code in ("NoSuchKey", "NoSuchVersion", "404", "NotFound")


class PurgeWorker:
    """Executes permanent S3 version deletion and DB chunk tombstone cleanup."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStorage,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage

    async def process_next_purge_task(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> bool:
        """Claim and execute one pending S3/DB purge task. Returns True if work existed."""
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    text(
                        "SELECT * FROM public.app_claim_next_purge_task(:worker_id, :lease_seconds)"
                    ),
                    {"worker_id": worker_id, "lease_seconds": lease_seconds},
                )
            ).mappings().first()

        if row is None:
            return False

        task = ClaimedPurgeTask(
            task_id=UUID(str(row["task_id"])),
            tenant_id=UUID(str(row["tenant_id"])),
            project_id=UUID(str(row["project_id"])),
            document_id=UUID(str(row["document_id"])),
            version_id=UUID(str(row["version_id"])) if row["version_id"] is not None else None,
            storage_key=str(row["storage_key"]),
            storage_version_id=str(row["storage_version_id"]),
            attempt=int(row["attempt"]),
        )

        try:
            try:
                await self._storage.delete_object_version(
                    task.storage_key, task.storage_version_id
                )
            except ClientError as exc:
                if not _is_not_found_s3_error(exc):
                    raise

            async with ScopedUnitOfWork(
                self._session_factory,
                tenant_id=task.tenant_id,
                project_id=task.project_id,
            ) as uow:
                if task.version_id is not None:
                    await uow.session.execute(
                        text(
                            """
                            DELETE FROM public.document_chunks
                            WHERE document_id = :doc_id AND version_id = :ver_id
                            """
                        ),
                        {"doc_id": task.document_id, "ver_id": task.version_id},
                    )
                    await uow.session.execute(
                        text(
                            """
                            UPDATE public.document_builds
                            SET status = 'purged', finished_at = COALESCE(finished_at, now())
                            WHERE version_id = :ver_id
                            """
                        ),
                        {"ver_id": task.version_id},
                    )
                    await uow.session.execute(
                        text(
                            """
                            UPDATE public.document_versions
                            SET status = 'purged'
                            WHERE id = :ver_id
                            """
                        ),
                        {"ver_id": task.version_id},
                    )

                await uow.session.execute(
                    text(
                        """
                        UPDATE public.purge_tasks
                        SET status = 'completed',
                            completed_at = now(),
                            updated_at = now(),
                            last_error = NULL
                        WHERE id = :task_id
                        """
                    ),
                    {"task_id": task.task_id},
                )

                remaining = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM public.purge_tasks
                            WHERE document_id = :doc_id AND status <> 'completed'
                            """
                        ),
                        {"doc_id": task.document_id},
                    )
                ).scalar_one()

                if int(remaining) == 0:
                    await uow.session.execute(
                        text(
                            """
                            UPDATE public.documents
                            SET status = 'purged',
                                updated_at = now()
                            WHERE id = :doc_id AND status IN ('withdrawn', 'purging')
                            """
                        ),
                        {"doc_id": task.document_id},
                    )
                    await uow.session.execute(
                        text(
                            """
                            INSERT INTO public.audit_events (
                                tenant_id, project_id, actor_id, action,
                                resource_type, resource_id, result, request_id, metadata_json
                            ) VALUES (
                                :tenant_id, :project_id, NULL, 'document.purged',
                                'document', :doc_id, 'succeeded', :request_id,
                                CAST(:metadata_json AS jsonb)
                            )
                            """
                        ),
                        {
                            "tenant_id": task.tenant_id,
                            "project_id": task.project_id,
                            "doc_id": task.document_id,
                            "request_id": f"purge-{task.task_id}",
                            "metadata_json": json.dumps(
                                {
                                    "storage_key": task.storage_key,
                                    "storage_version_id": task.storage_version_id,
                                }
                            ),
                        },
                    )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("purge_task_failed", task_id=str(task.task_id))
            async with self._session_factory() as session, session.begin():
                await session.execute(
                    text("SELECT public.app_complete_purge_task(:task_id, false, :err)"),
                    {"task_id": task.task_id, "err": f"{type(exc).__name__}: {exc}"[:500]},
                )
            return True
