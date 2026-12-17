"""Security hardening: analytics RO role, gateway vision_ocr, OCR truncation & approval TTL/preconditions.

Revision ID: 0011_sec_ocr_gw_approvals
Revises: 0010_qwen_embed_hnsw_idx
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0011_sec_ocr_gw_approvals"
down_revision: str | Sequence[str] | None = "0010_qwen_embed_hnsw_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ANALYTICS_TABLES: tuple[str, ...] = (
    "analytics_vehicle_inventory",
    "analytics_auction_deals",
    "analytics_warranty_claims",
)


def _analytics_ro_policy_stmts(table_name: str) -> tuple[str, str]:
    return (
        f"DROP POLICY IF EXISTS p_analytics_ro_{table_name}_scope ON public.{table_name};",
        (
            f"CREATE POLICY p_analytics_ro_{table_name}_scope ON public.{table_name} "
            "FOR SELECT TO automind_analytics_ro "
            "USING ("
            "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
            "AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid"
            ");"
        ),
    )


_UPGRADE_STATEMENTS: tuple[str, ...] = (
    # 1. Read-only least-privilege role for Text2SQL analytics queries
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'automind_analytics_ro') THEN
            CREATE ROLE automind_analytics_ro
                LOGIN
                PASSWORD 'automind_analytics_ro_dev_pwd'
                NOSUPERUSER
                NOCREATEDB
                NOCREATEROLE
                NOREPLICATION
                NOBYPASSRLS;
        END IF;
    END
    $$;
    """,
    """
    DO $$
    BEGIN
        EXECUTE format('GRANT CONNECT ON DATABASE %I TO automind_analytics_ro', current_database());
    END
    $$;
    """,
    "GRANT USAGE ON SCHEMA public TO automind_analytics_ro;",
    (
        "GRANT SELECT ON "
        "public.v_analytics_vehicle_inventory, "
        "public.v_analytics_auction_deals, "
        "public.v_analytics_warranty_claims, "
        "public.analytics_vehicle_inventory, "
        "public.analytics_auction_deals, "
        "public.analytics_warranty_claims "
        "TO automind_analytics_ro;"
    ),
    *(stmt for tbl in _ANALYTICS_TABLES for stmt in _analytics_ro_policy_stmts(tbl)),
    # 2. Expand model_profiles.model_type & model_call_records.call_kind for Vision OCR
    """
    DO $$
    DECLARE
        con_name text;
    BEGIN
        FOR con_name IN
            SELECT c.conname
            FROM pg_constraint AS c
            WHERE c.conrelid = 'public.model_profiles'::regclass
              AND c.contype = 'c'
              AND pg_get_constraintdef(c.oid) ILIKE '%model_type%'
        LOOP
            EXECUTE format('ALTER TABLE public.model_profiles DROP CONSTRAINT %I', con_name);
        END LOOP;
    END
    $$;
    """,
    """
    ALTER TABLE public.model_profiles
        ADD CONSTRAINT ck_model_profiles_model_type
        CHECK (model_type IN ('chat', 'embedding', 'reranker', 'vision_ocr'));
    """,
    """
    DO $$
    DECLARE
        con_name text;
    BEGIN
        FOR con_name IN
            SELECT c.conname
            FROM pg_constraint AS c
            WHERE c.conrelid = 'public.model_call_records'::regclass
              AND c.contype = 'c'
              AND pg_get_constraintdef(c.oid) ILIKE '%call_kind%'
        LOOP
            EXECUTE format('ALTER TABLE public.model_call_records DROP CONSTRAINT %I', con_name);
        END LOOP;
    END
    $$;
    """,
    """
    ALTER TABLE public.model_call_records
        ADD CONSTRAINT ck_model_call_records_call_kind
        CHECK (call_kind IN ('doc_embed', 'query_embed', 'rerank', 'chat', 'rewrite', 'vision_ocr'));
    """,
    # 3. Seed Vision OCR model profiles & tenant grants
    """
    INSERT INTO public.model_profiles (
        id, name, provider, model_revision, model_type, endpoint_class, base_url,
        credential_ref, embedding_dimension, embedding_space_id, supports_hard_budget,
        max_input_tokens, max_output_tokens, input_cost_per_1k_micro, output_cost_per_1k_micro,
        data_region, max_allowed_data_class, enabled
    )
    VALUES
        (
            '01930000-0000-7000-8000-000000000806'::uuid,
            'fake-vision-ocr-default',
            'fake',
            'fake-vision-ocr-v1',
            'vision_ocr',
            'mock',
            '',
            '',
            NULL,
            NULL,
            true,
            8192,
            4096,
            80,
            160,
            'cn-local',
            'confidential',
            true
        ),
        (
            '01930000-0000-7000-8000-000000000813'::uuid,
            'qwen-vl-ocr',
            'qwen',
            'qwen-vl-ocr',
            'vision_ocr',
            'cloud_public',
            'https://dashscope.aliyuncs.com/compatible-mode/v1',
            'QWEN_API_KEY',
            NULL,
            NULL,
            true,
            8192,
            4096,
            1500,
            4500,
            'cn-dashscope',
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
           p.profile_id,
           'confidential',
           ARRAY['cn-local', 'cn-dashscope']::text[],
           true
    FROM public.tenant_model_grants AS tmg
    CROSS JOIN (
        VALUES
            ('01930000-0000-7000-8000-000000000806'::uuid),
            ('01930000-0000-7000-8000-000000000813'::uuid)
    ) AS p(profile_id)
    WHERE tmg.profile_id = '01930000-0000-7000-8000-000000000802'::uuid
    ON CONFLICT (tenant_id, profile_id) DO NOTHING;
    """,
    # 4. Track processed_pages separately from page_count in ocr_review_tasks
    """
    ALTER TABLE public.ocr_review_tasks
        ADD COLUMN IF NOT EXISTS processed_pages integer NOT NULL DEFAULT 1
        CHECK (processed_pages >= 0);
    """,
    """
    UPDATE public.ocr_review_tasks
    SET processed_pages = page_count
    WHERE processed_pages <> page_count;
    """,
    # 5. Agent approval TTL, precondition check, and expired status
    """
    ALTER TABLE public.agent_tool_approvals
        ADD COLUMN IF NOT EXISTS expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
        ADD COLUMN IF NOT EXISTS precondition_json jsonb NOT NULL DEFAULT '{}'::jsonb;
    """,
    """
    DO $$
    DECLARE
        con_name text;
    BEGIN
        FOR con_name IN
            SELECT c.conname
            FROM pg_constraint AS c
            WHERE c.conrelid = 'public.agent_tool_approvals'::regclass
              AND c.contype = 'c'
              AND pg_get_constraintdef(c.oid) ILIKE '%status%'
        LOOP
            EXECUTE format('ALTER TABLE public.agent_tool_approvals DROP CONSTRAINT %I', con_name);
        END LOOP;
    END
    $$;
    """,
    """
    ALTER TABLE public.agent_tool_approvals
        ADD CONSTRAINT ck_agent_tool_approvals_status
        CHECK (status IN ('pending_approval', 'approved_executed', 'rejected', 'failed', 'expired'));
    """,
)


_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE public.agent_tool_approvals DROP CONSTRAINT IF EXISTS ck_agent_tool_approvals_status;",
    """
    ALTER TABLE public.agent_tool_approvals
        DROP COLUMN IF EXISTS precondition_json,
        DROP COLUMN IF EXISTS expires_at;
    """,
    """
    ALTER TABLE public.agent_tool_approvals
        ADD CONSTRAINT ck_agent_tool_approvals_status
        CHECK (status IN ('pending_approval', 'approved_executed', 'rejected', 'failed'));
    """,
    "ALTER TABLE public.ocr_review_tasks DROP COLUMN IF EXISTS processed_pages;",
    """
    DELETE FROM public.tenant_model_grants
    WHERE profile_id IN (
        '01930000-0000-7000-8000-000000000806'::uuid,
        '01930000-0000-7000-8000-000000000813'::uuid
    );
    """,
    """
    DELETE FROM public.model_profiles
    WHERE id IN (
        '01930000-0000-7000-8000-000000000806'::uuid,
        '01930000-0000-7000-8000-000000000813'::uuid
    )
    AND NOT EXISTS (
        SELECT 1
        FROM public.model_call_records
        WHERE profile_id = public.model_profiles.id
    );
    """,
    "ALTER TABLE public.model_call_records DROP CONSTRAINT IF EXISTS ck_model_call_records_call_kind;",
    """
    ALTER TABLE public.model_call_records
        ADD CONSTRAINT ck_model_call_records_call_kind
        CHECK (call_kind IN ('doc_embed', 'query_embed', 'rerank', 'chat', 'rewrite'));
    """,
    "ALTER TABLE public.model_profiles DROP CONSTRAINT IF EXISTS ck_model_profiles_model_type;",
    """
    ALTER TABLE public.model_profiles
        ADD CONSTRAINT ck_model_profiles_model_type
        CHECK (model_type IN ('chat', 'embedding', 'reranker'));
    """,
    *(f"DROP POLICY IF EXISTS p_analytics_ro_{tbl}_scope ON public.{tbl};" for tbl in _ANALYTICS_TABLES),
    (
        "REVOKE SELECT ON "
        "public.v_analytics_vehicle_inventory, "
        "public.v_analytics_auction_deals, "
        "public.v_analytics_warranty_claims, "
        "public.analytics_vehicle_inventory, "
        "public.analytics_auction_deals, "
        "public.analytics_warranty_claims "
        "FROM automind_analytics_ro;"
    ),
)


def upgrade() -> None:
    """Apply security hardening migration."""
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    """Revert security hardening migration."""
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
