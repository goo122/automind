"""M9 Expand migration: Alibaba Cloud DashScope text-embedding-v3 space and profile seed.

Revision ID: 0009_qwen_embedding_v3
Revises: 0008_m8_ocr_text2sql_agent
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0009_qwen_embedding_v3"
down_revision: str | Sequence[str] | None = "0008_m8_ocr_text2sql_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    """
    INSERT INTO public.embedding_spaces (id, model_name, dimension, metric, status)
    VALUES (
        '01930000-0000-7000-8000-000000000911'::uuid,
        'text-embedding-v3',
        1024,
        'cosine',
        'active'
    )
    ON CONFLICT (id) DO NOTHING;
    """,
    """
    INSERT INTO public.model_profiles (
        id, name, provider, model_revision, model_type, endpoint_class, base_url,
        credential_ref, embedding_dimension, embedding_space_id, supports_hard_budget,
        max_input_tokens, max_output_tokens, input_cost_per_1k_micro, output_cost_per_1k_micro,
        data_region, max_allowed_data_class, enabled
    )
    VALUES (
        '01930000-0000-7000-8000-000000000812'::uuid,
        'qwen-text-embedding-v3',
        'qwen',
        'text-embedding-v3',
        'embedding',
        'cloud_public',
        'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'QWEN_API_KEY',
        1024,
        '01930000-0000-7000-8000-000000000911'::uuid,
        true,
        8192,
        0,
        500,
        0,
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
           '01930000-0000-7000-8000-000000000812'::uuid,
           'confidential',
           ARRAY['cn-local', 'cn-dashscope']::text[],
           true
    FROM public.tenant_model_grants AS tmg
    WHERE tmg.profile_id = '01930000-0000-7000-8000-000000000802'::uuid
    ON CONFLICT (tenant_id, profile_id) DO NOTHING;
    """,
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    """
    UPDATE public.project_ai_settings
    SET embedding_profile_id = '01930000-0000-7000-8000-000000000802'::uuid,
        updated_at = now()
    WHERE embedding_profile_id = '01930000-0000-7000-8000-000000000812'::uuid;
    """,
    """
    DELETE FROM public.tenant_model_grants
    WHERE profile_id = '01930000-0000-7000-8000-000000000812'::uuid;
    """,
    """
    DELETE FROM public.model_profiles
    WHERE id = '01930000-0000-7000-8000-000000000812'::uuid
      AND NOT EXISTS (
          SELECT 1
          FROM public.model_call_records
          WHERE profile_id = '01930000-0000-7000-8000-000000000812'::uuid
      );
    """,
    """
    DELETE FROM public.embedding_spaces
    WHERE id = '01930000-0000-7000-8000-000000000911'::uuid
      AND NOT EXISTS (
          SELECT 1
          FROM public.index_generations
          WHERE embedding_space_id = '01930000-0000-7000-8000-000000000911'::uuid
      )
      AND NOT EXISTS (
          SELECT 1
          FROM public.document_chunks
          WHERE embedding_space_id = '01930000-0000-7000-8000-000000000911'::uuid
      );
    """,
)


def upgrade() -> None:
    """Apply Qwen text-embedding-v3 embedding space, profile, and tenant grants."""
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    """Revert Qwen text-embedding-v3 seed data when unreferenced."""
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
