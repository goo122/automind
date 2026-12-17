"""M5 Expand migration: DR security change ledger, project freeze state, and metrics snapshot.

Revision ID: 0006_m5_dr_freeze_ledger
Revises: 0005_m3_crossdim_indexes
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006_m5_dr_freeze_ledger"
down_revision: str | Sequence[str] | None = "0005_m3_crossdim_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    """
    ALTER TABLE public.projects
        ADD COLUMN IF NOT EXISTS maintenance_note text NULL;
    """,
    """
    CREATE TABLE public.security_change_ledger (
        seq_no       bigserial PRIMARY KEY,
        tenant_id    uuid NULL,
        project_id   uuid NULL,
        event_type   text NOT NULL CHECK (
            event_type IN ('member_revoked', 'user_disabled', 'doc_withdrawn')
        ),
        target_id    uuid NOT NULL,
        actor_id     uuid NULL,
        summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at   timestamptz NOT NULL DEFAULT now()
    );
    """,
    """
    CREATE INDEX idx_security_ledger_scope_seq
        ON public.security_change_ledger (tenant_id, project_id, seq_no);
    """,
    "ALTER TABLE public.security_change_ledger ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.security_change_ledger FORCE ROW LEVEL SECURITY;",
    """
    CREATE POLICY security_change_ledger_platform_admin ON public.security_change_ledger
        FOR ALL
        USING (current_setting('app.is_platform_admin', true) = 'true')
        WITH CHECK (current_setting('app.is_platform_admin', true) = 'true');
    """,
    """
    CREATE TABLE public.project_freeze_states (
        tenant_id       uuid NOT NULL,
        project_id      uuid NOT NULL,
        frozen          boolean NOT NULL DEFAULT false,
        freeze_reason   text NOT NULL DEFAULT '',
        expected_seq_no bigint NULL,
        replayed_seq_no bigint NULL,
        frozen_at       timestamptz NULL,
        unfrozen_by     text NULL,
        unfrozen_at     timestamptz NULL,
        updated_at      timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, project_id),
        FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE CASCADE
    );
    """,
    "ALTER TABLE public.project_freeze_states ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.project_freeze_states FORCE ROW LEVEL SECURITY;",
    """
    CREATE POLICY project_freeze_states_platform_admin ON public.project_freeze_states
        FOR ALL
        USING (current_setting('app.is_platform_admin', true) = 'true')
        WITH CHECK (current_setting('app.is_platform_admin', true) = 'true');
    """,
    """
    CREATE OR REPLACE FUNCTION public.app_record_security_ledger(
        p_tenant_id uuid,
        p_project_id uuid,
        p_event_type text,
        p_target_id uuid,
        p_actor_id uuid,
        p_summary jsonb
    )
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
    DECLARE
        v_seq bigint;
    BEGIN
        INSERT INTO public.security_change_ledger (
            tenant_id, project_id, event_type, target_id, actor_id, summary_json
        ) VALUES (
            p_tenant_id, p_project_id, p_event_type, p_target_id, p_actor_id,
            COALESCE(p_summary, '{}'::jsonb)
        )
        RETURNING seq_no INTO v_seq;
        RETURN v_seq;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION public.app_is_project_frozen(
        p_tenant_id uuid,
        p_project_id uuid
    )
    RETURNS TABLE (
        frozen boolean,
        freeze_reason text
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
        SELECT pfs.frozen, pfs.freeze_reason
        FROM public.project_freeze_states AS pfs
        WHERE pfs.tenant_id = p_tenant_id
          AND pfs.project_id = p_project_id;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION public.app_metrics_snapshot()
    RETURNS TABLE (
        oldest_queued_seconds double precision,
        queued_jobs bigint,
        running_jobs bigint,
        failed_jobs bigint,
        unknown_model_calls bigint,
        total_model_calls bigint
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
        SELECT
            COALESCE(
                (
                    SELECT EXTRACT(EPOCH FROM (now() - MIN(created_at)))::double precision
                    FROM public.document_processing_jobs
                    WHERE status = 'queued'
                ),
                0.0
            ) AS oldest_queued_seconds,
            (SELECT count(*) FROM public.document_processing_jobs WHERE status = 'queued') AS queued_jobs,
            (SELECT count(*) FROM public.document_processing_jobs WHERE status = 'running') AS running_jobs,
            (
                SELECT count(*)
                FROM public.document_processing_jobs
                WHERE status IN ('failed', 'dead_letter')
            ) AS failed_jobs,
            (SELECT count(*) FROM public.model_call_records WHERE status = 'unknown') AS unknown_model_calls,
            (SELECT count(*) FROM public.model_call_records) AS total_model_calls;
    $$;
    """,
    """
    REVOKE ALL ON FUNCTION public.app_record_security_ledger(
        uuid, uuid, text, uuid, uuid, jsonb
    ) FROM PUBLIC;
    """,
    """
    GRANT EXECUTE ON FUNCTION public.app_record_security_ledger(
        uuid, uuid, text, uuid, uuid, jsonb
    ) TO automind_api, automind_worker;
    """,
    "REVOKE ALL ON FUNCTION public.app_is_project_frozen(uuid, uuid) FROM PUBLIC;",
    """
    GRANT EXECUTE ON FUNCTION public.app_is_project_frozen(uuid, uuid)
        TO automind_api, automind_worker;
    """,
    "REVOKE ALL ON FUNCTION public.app_metrics_snapshot() FROM PUBLIC;",
    """
    GRANT EXECUTE ON FUNCTION public.app_metrics_snapshot()
        TO automind_api, automind_worker;
    """,
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP FUNCTION IF EXISTS public.app_metrics_snapshot();",
    "DROP FUNCTION IF EXISTS public.app_is_project_frozen(uuid, uuid);",
    """
    DROP FUNCTION IF EXISTS public.app_record_security_ledger(
        uuid, uuid, text, uuid, uuid, jsonb
    );
    """,
    "DROP TABLE IF EXISTS public.project_freeze_states;",
    "DROP TABLE IF EXISTS public.security_change_ledger;",
    "ALTER TABLE public.projects DROP COLUMN IF EXISTS maintenance_note;",
)


def upgrade() -> None:
    """Add Expand-compatible DR security ledger, project freeze states, and metrics helper."""
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    """Revert M5 DR ledger, project freeze state, metrics helper, and Expand column."""
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
