"""Stage 1 Disaster Recovery ledger export, S3 verification, tail-gap freeze, and unfreeze."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db import create_engine
from app.core.logging import get_logger
from app.core.storage import S3ObjectStorage

logger = get_logger(__name__)


@dataclass(frozen=True)
class S3IntegrityResult:
    """Summary of SHA-256 verification across published document versions."""

    checked_versions: int
    mismatched_versions: list[str]
    missing_objects: list[str]

    @property
    def ok(self) -> bool:
        return not self.mismatched_versions and not self.missing_objects


@dataclass(frozen=True)
class ReconcileResult:
    """Outcome of Stage 1 post-restore security reconciliation."""

    status: str  # "reconciled_clean" | "frozen_tail_gap"
    sessions_cleared: int
    stale_jobs_reset: int
    restored_max_seq: int
    replayed_count: int
    max_visible_seq: int
    expected_last_seq: int
    frozen_projects: list[str]
    s3_checked: int
    s3_ok: bool


def mirror_ledger_entry_to_file(
    ledger_path: str,
    entry: dict[str, Any],
) -> None:
    """Append a single security ledger JSONL entry to an external fault-domain path."""
    if not ledger_path.strip():
        return
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


async def record_ledger_in_session(
    session: AsyncSession,
    *,
    tenant_id: UUID | None,
    project_id: UUID | None,
    event_type: str,
    target_id: UUID,
    actor_id: UUID | None,
    summary: dict[str, object],
    dr_ledger_path: str = "",
) -> int:
    """Record a monotonic security change entry inside the active DB transaction."""
    seq_no = int(
        (
            await session.execute(
                text(
                    """
                    SELECT public.app_record_security_ledger(
                        :tenant_id,
                        :project_id,
                        :event_type,
                        :target_id,
                        :actor_id,
                        CAST(:summary_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "event_type": event_type,
                    "target_id": target_id,
                    "actor_id": actor_id,
                    "summary_json": json.dumps(summary, ensure_ascii=False),
                },
            )
        ).scalar_one()
    )
    if dr_ledger_path:
        mirror_ledger_entry_to_file(
            dr_ledger_path,
            {
                "seq_no": seq_no,
                "tenant_id": str(tenant_id) if tenant_id else None,
                "project_id": str(project_id) if project_id else None,
                "event_type": event_type,
                "target_id": str(target_id),
                "actor_id": str(actor_id) if actor_id else None,
                "summary": summary,
                "recorded_at": datetime.now(UTC).isoformat(),
            },
        )
    return seq_no


class Stage1DRService:
    """Executes Stage 1 PITR + S3 versioning + security ledger reconciliation and freeze."""

    def __init__(self, *, database_url: str, storage: S3ObjectStorage | None = None) -> None:
        self._database_url = database_url
        self._storage = storage

    def _engine(self) -> AsyncEngine:
        return create_engine(self._database_url)

    async def export_ledger(
        self,
        *,
        out_path: Path,
        custodian: str,
        drop_tail_count: int = 0,
    ) -> dict[str, Any]:
        """Export security_change_ledger to JSONL + custodian manifest."""
        engine = self._engine()
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
                rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT seq_no, tenant_id, project_id, event_type,
                                   target_id, actor_id, summary_json, created_at
                            FROM public.security_change_ledger
                            ORDER BY seq_no ASC
                            """
                        )
                    )
                ).mappings().all()
        finally:
            await engine.dispose()

        all_entries = [
            {
                "seq_no": int(r["seq_no"]),
                "tenant_id": str(r["tenant_id"]) if r["tenant_id"] else None,
                "project_id": str(r["project_id"]) if r["project_id"] else None,
                "event_type": str(r["event_type"]),
                "target_id": str(r["target_id"]),
                "actor_id": str(r["actor_id"]) if r["actor_id"] else None,
                "summary": dict(r["summary_json"] or {}),
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ]
        true_last_seq = all_entries[-1]["seq_no"] if all_entries else 0
        visible_entries = (
            all_entries[:-drop_tail_count] if drop_tail_count > 0 else list(all_entries)
        )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(
            json.dumps(item, ensure_ascii=False, sort_keys=True) for item in visible_entries
        )
        if payload:
            payload += "\n"
        out_path.write_text(payload, encoding="utf-8")
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        manifest = {
            "custodian": custodian,
            "exported_at": datetime.now(UTC).isoformat(),
            "last_acked_seq": true_last_seq,
            "visible_count": len(visible_entries),
            "dropped_tail_count": drop_tail_count,
            "sha256": digest,
            "ledger_path": str(out_path),
        }
        manifest_path = out_path.with_suffix(".manifest.json")
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return manifest

    async def verify_s3_integrity(self) -> S3IntegrityResult:
        """Verify S3 objects and SHA-256 checksums for all published document versions."""
        if self._storage is None:
            return S3IntegrityResult(checked_versions=0, mismatched_versions=[], missing_objects=[])

        engine = self._engine()
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
                rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT d.id AS document_id, dv.id AS version_id,
                                   dv.storage_key, dv.storage_version_id, dv.checksum_sha256
                            FROM public.documents AS d
                            JOIN public.document_versions AS dv
                              ON dv.id = d.published_version_id
                            WHERE d.status = 'active'
                            """
                        )
                    )
                ).mappings().all()
        finally:
            await engine.dispose()

        mismatched: list[str] = []
        missing: list[str] = []
        for r in rows:
            skey = str(r["storage_key"])
            svid = str(r["storage_version_id"])
            expected_sha = str(r["checksum_sha256"])
            try:
                stream = await self._storage.open_stream(skey, svid)
                try:
                    raw = stream.read()
                finally:
                    stream.close()
                actual_sha = hashlib.sha256(raw).hexdigest()
                if actual_sha != expected_sha:
                    mismatched.append(f"{r['document_id']}:{r['version_id']}")
            except Exception:  # noqa: BLE001
                missing.append(f"{r['document_id']}:{r['version_id']}")

        return S3IntegrityResult(
            checked_versions=len(rows),
            mismatched_versions=mismatched,
            missing_objects=missing,
        )

    async def recover_and_reconcile(
        self,
        *,
        ledger_path: Path,
        expected_last_seq: int,
        custodian: str,
    ) -> ReconcileResult:
        """Verify S3, clear auth_sessions, replay visible ledger, and freeze on tail gap."""
        s3_res = await self.verify_s3_integrity()
        visible_entries: list[dict[str, Any]] = []
        if ledger_path.exists():
            for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if line:
                    visible_entries.append(json.loads(line))
        visible_entries.sort(key=lambda item: int(item["seq_no"]))

        engine = self._engine()
        replayed = 0
        frozen_projects: list[str] = []
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))

                # 1. Force re-login across entire cluster
                del_res = await conn.execute(text("DELETE FROM public.auth_sessions"))
                sessions_cleared = int(del_res.rowcount or 0)

                # 2. Reset any in-flight/stale ingestion leases cleanly
                reset_res = await conn.execute(
                    text(
                        """
                        UPDATE public.document_processing_jobs
                        SET status = 'queued',
                            lease_owner = NULL,
                            lease_until = NULL,
                            updated_at = now()
                        WHERE status = 'running'
                        """
                    )
                )
                stale_jobs_reset = int(reset_res.rowcount or 0)

                # 3. Determine restored DB max ledger seq_no
                restored_max_seq = int(
                    (
                        await conn.execute(
                            text(
                                "SELECT COALESCE(MAX(seq_no), 0) "
                                "FROM public.security_change_ledger"
                            )
                        )
                    ).scalar_one()
                )

                # 4. Replay visible entries beyond restored checkpoint
                seq_numbers = [int(e["seq_no"]) for e in visible_entries]
                max_visible_seq = max(seq_numbers) if seq_numbers else restored_max_seq

                for entry in visible_entries:
                    seq = int(entry["seq_no"])
                    if seq <= restored_max_seq:
                        continue
                    replayed += 1
                    ev_type = str(entry["event_type"])
                    tid = UUID(entry["tenant_id"]) if entry.get("tenant_id") else None
                    pid = UUID(entry["project_id"]) if entry.get("project_id") else None
                    target_id = UUID(entry["target_id"])

                    if ev_type == "member_revoked" and tid is not None:
                        if pid is None:
                            await conn.execute(
                                text(
                                    "DELETE FROM public.project_memberships "
                                    "WHERE tenant_id = :tid AND user_id = :uid"
                                ),
                                {"tid": tid, "uid": target_id},
                            )
                            await conn.execute(
                                text(
                                    "DELETE FROM public.tenant_memberships "
                                    "WHERE tenant_id = :tid AND user_id = :uid"
                                ),
                                {"tid": tid, "uid": target_id},
                            )
                        else:
                            await conn.execute(
                                text(
                                    "DELETE FROM public.project_memberships "
                                    "WHERE tenant_id = :tid AND project_id = :pid "
                                    "  AND user_id = :uid"
                                ),
                                {"tid": tid, "pid": pid, "uid": target_id},
                            )
                    elif ev_type == "user_disabled":
                        await conn.execute(
                            text(
                                "UPDATE public.users "
                                "SET status = 'disabled', revision = revision + 1, "
                                "    updated_at = now() "
                                "WHERE id = :uid"
                            ),
                            {"uid": target_id},
                        )
                    elif ev_type == "doc_withdrawn" and tid is not None and pid is not None:
                        await conn.execute(
                            text(
                                """
                                UPDATE public.documents
                                SET status = 'withdrawn',
                                    published_version_id = NULL,
                                    desired_version_id = NULL,
                                    withdrawn_at = COALESCE(withdrawn_at, now()),
                                    revision = revision + 1,
                                    updated_at = now()
                                WHERE id = :doc_id AND tenant_id = :tid AND project_id = :pid
                                """
                            ),
                            {"doc_id": target_id, "tid": tid, "pid": pid},
                        )
                        await conn.execute(
                            text(
                                "SELECT public.app_propagate_document_withdrawal(:tid, :pid, :doc)"
                            ),
                            {"tid": tid, "pid": pid, "doc": target_id},
                        )

                # 5. Tail gap / continuity proof check
                has_continuity_gap = False
                if seq_numbers:
                    expected_range = list(range(min(seq_numbers), max(seq_numbers) + 1))
                    if seq_numbers != expected_range:
                        has_continuity_gap = True
                if max_visible_seq < expected_last_seq:
                    has_continuity_gap = True

                status = "reconciled_clean"
                if has_continuity_gap or not s3_res.ok:
                    status = "frozen_tail_gap"
                    proj_rows = (
                        await conn.execute(
                            text(
                                "SELECT tenant_id, id AS project_id "
                                "FROM public.projects WHERE status = 'active'"
                            )
                        )
                    ).mappings().all()
                    reason = (
                        f"DR_LEDGER_TAIL_GAP (visible={max_visible_seq}, "
                        f"expected={expected_last_seq}, custodian={custodian})"
                    )
                    for pr in proj_rows:
                        await conn.execute(
                            text(
                                """
                                INSERT INTO public.project_freeze_states (
                                    tenant_id, project_id, frozen, freeze_reason,
                                    expected_seq_no, replayed_seq_no, frozen_at, updated_at
                                ) VALUES (
                                    :tid, :pid, true, :reason, :exp_seq, :rep_seq, now(), now()
                                )
                                ON CONFLICT (tenant_id, project_id) DO UPDATE
                                SET frozen = true,
                                    freeze_reason = EXCLUDED.freeze_reason,
                                    expected_seq_no = EXCLUDED.expected_seq_no,
                                    replayed_seq_no = EXCLUDED.replayed_seq_no,
                                    frozen_at = now(),
                                    updated_at = now()
                                """
                            ),
                            {
                                "tid": pr["tenant_id"],
                                "pid": pr["project_id"],
                                "reason": reason,
                                "exp_seq": expected_last_seq,
                                "rep_seq": max_visible_seq,
                            },
                        )
                        frozen_projects.append(f"{pr['tenant_id']}:{pr['project_id']}")

                await conn.execute(
                    text(
                        "SELECT public.app_record_security_event("
                        "NULL, NULL, :actor_id, 'dr.reconcile', 'cluster', NULL, "
                        ":res, 'cli-dr', CAST(:meta AS jsonb))"
                    ),
                    {
                        "actor_id": None,
                        "res": "denied" if status == "frozen_tail_gap" else "succeeded",
                        "meta": json.dumps(
                            {
                                "reconcile_status": status,
                                "custodian": custodian,
                                "sessions_cleared": sessions_cleared,
                                "replayed_count": replayed,
                                "max_visible_seq": max_visible_seq,
                                "expected_last_seq": expected_last_seq,
                                "frozen_count": len(frozen_projects),
                            }
                        ),
                    },
                )

                return ReconcileResult(
                    status=status,
                    sessions_cleared=sessions_cleared,
                    stale_jobs_reset=stale_jobs_reset,
                    restored_max_seq=restored_max_seq,
                    replayed_count=replayed,
                    max_visible_seq=max_visible_seq,
                    expected_last_seq=expected_last_seq,
                    frozen_projects=frozen_projects,
                    s3_checked=s3_res.checked_versions,
                    s3_ok=s3_res.ok,
                )
        finally:
            await engine.dispose()

    async def unfreeze_project(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        operator: str,
        note: str,
    ) -> dict[str, Any]:
        """Unfreeze a project after manual out-of-band identity/withdrawal reconciliation."""
        engine = self._engine()
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.project_freeze_states (
                            tenant_id, project_id, frozen, freeze_reason,
                            unfrozen_by, unfrozen_at, updated_at
                        ) VALUES (
                            :tid, :pid, false, :note, :op, now(), now()
                        )
                        ON CONFLICT (tenant_id, project_id) DO UPDATE
                        SET frozen = false,
                            freeze_reason = EXCLUDED.freeze_reason,
                            unfrozen_by = EXCLUDED.unfrozen_by,
                            unfrozen_at = now(),
                            updated_at = now()
                        """
                    ),
                    {"tid": tenant_id, "pid": project_id, "note": note, "op": operator},
                )
                await conn.execute(
                    text(
                        "SELECT public.app_record_security_event("
                        ":tid, :pid, NULL, 'dr.project_unfrozen', 'project', :pid, "
                        "'succeeded', 'cli-dr', CAST(:meta AS jsonb))"
                    ),
                    {
                        "tid": tenant_id,
                        "pid": project_id,
                        "meta": json.dumps({"operator": operator, "note": note}),
                    },
                )
        finally:
            await engine.dispose()
        return {
            "status": "unfrozen",
            "tenant_id": str(tenant_id),
            "project_id": str(project_id),
            "operator": operator,
        }
