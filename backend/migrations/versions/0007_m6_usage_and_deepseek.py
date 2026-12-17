"""M6 Expand migration: tenant-scoped call count helper and DeepSeek Chat profile seed.

Revision ID: 0007_m6_usage_deepseek
Revises: 0006_m5_dr_freeze_ledger
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007_m6_usage_deepseek"
down_revision: str | Sequence[str] | None = "0006_m5_dr_freeze_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    """
    CREATE FUNCTION public.app_tenant_model_call_counts(
        p_tenant_id uuid,
        p_budget_date date
    )
    RETURNS TABLE (
        total_calls integer,
        unknown_calls integer
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        IF current_setting('app.is_platform_admin', true) <> 'true'
           AND p_tenant_id IS DISTINCT FROM NULLIF(current_setting('app.tenant_id', true), '')::uuid THEN
            RAISE EXCEPTION 'tenant scope mismatch' USING ERRCODE = '42501';
        END IF;

        RETURN QUERY
        SELECT count(*)::integer,
               count(*) FILTER (WHERE status = 'unknown')::integer
        FROM public.model_call_records
        WHERE tenant_id = p_tenant_id
          AND budget_date = p_budget_date;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_tenant_model_call_counts(uuid, date) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_tenant_model_call_counts(uuid, date) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_tenant_model_call_counts(uuid, date) TO automind_api;",
    """
    INSERT INTO public.model_profiles (
        id, name, provider, model_revision, model_type, endpoint_class, base_url,
        credential_ref, embedding_dimension, embedding_space_id, supports_hard_budget,
        max_input_tokens, max_output_tokens, input_cost_per_1k_micro, output_cost_per_1k_micro,
        data_region, max_allowed_data_class, enabled
    )
    VALUES (
        '01930000-0000-7000-8000-000000000811'::uuid,
        'deepseek-chat',
        'deepseek',
        'deepseek-chat',
        'chat',
        'cloud_public',
        'https://api.deepseek.com/v1',
        'DEEPSEEK_API_KEY',
        NULL,
        NULL,
        true,
        32768,
        2048,
        2000,
        8000,
        'cn-deepseek',
        'confidential',
        true
    )
    ON CONFLICT (id) DO NOTHING;
    """,
    """
    INSERT INTO public.tenant_model_grants (
        tenant_id, profile_id, allowed_data_class, allowed_regions, enabled
    )
    SELECT tmg.tenant_id,
           '01930000-0000-7000-8000-000000000811'::uuid,
           'confidential',
           ARRAY['cn-local', 'cn-deepseek']::text[],
           true
    FROM public.tenant_model_grants AS tmg
    WHERE tmg.profile_id = '01930000-0000-7000-8000-000000000801'::uuid
    ON CONFLICT (tenant_id, profile_id) DO NOTHING;
    """,
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    """
    UPDATE public.project_ai_settings
    SET chat_profile_id = '01930000-0000-7000-8000-000000000801'::uuid,
        updated_at = now()
    WHERE chat_profile_id = '01930000-0000-7000-8000-000000000811'::uuid;
    """,
    """
    DELETE FROM public.tenant_model_grants
    WHERE profile_id = '01930000-0000-7000-8000-000000000811'::uuid;
    """,
    """
    DELETE FROM public.model_profiles
    WHERE id = '01930000-0000-7000-8000-000000000811'::uuid
      AND NOT EXISTS (
          SELECT 1
          FROM public.model_call_records
          WHERE profile_id = '01930000-0000-7000-8000-000000000811'::uuid
      );
    """,
    "DROP FUNCTION IF EXISTS public.app_tenant_model_call_counts(uuid, date);",
)


def upgrade() -> None:
    """Apply M6 tenant call count helper and DeepSeek Chat profile seed."""
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    """Revert M6 helper function and DeepSeek Chat seed."""
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
