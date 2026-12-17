"""M3 models, budgets, concurrency slots, cross-dimension chunks, rebuilds, QA, and RLS.

Revision ID: 0004_m3_models_budgets_qa_and_crossdim
Revises: 0003_m2_knowledge_ingestion
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_m3_models_budgets_qa"
down_revision: str | Sequence[str] | None = "0003_m2_knowledge_ingestion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _exec_all(statements: Sequence[str]) -> None:
    """Execute SQL statements individually (required by asyncpg prepared statements)."""
    for stmt in statements:
        op.execute(stmt)


UPGRADE_STATEMENTS: tuple[str, ...] = (
    # 1. Cross-dimension support on embedding_spaces, index_generations, document_builds, chunks
    "DROP INDEX IF EXISTS public.idx_document_chunks_embedding_hnsw;",
    "ALTER TABLE public.embedding_spaces ADD CONSTRAINT uq_embedding_spaces_id_dim UNIQUE (id, dimension);",
    """
    INSERT INTO public.embedding_spaces (id, model_name, dimension, metric, status)
    VALUES
        ('01930000-0000-7000-8000-000000000902'::uuid, 'fake-embed-1536-v1', 1536, 'cosine', 'active'),
        ('01930000-0000-7000-8000-000000000903'::uuid, 'fake-embed-3072-v1', 3072, 'cosine', 'active')
    ON CONFLICT (id) DO NOTHING;
    """,
    "ALTER TABLE public.document_chunks ALTER COLUMN embedding TYPE vector USING embedding::vector;",
    "ALTER TABLE public.document_chunks ALTER COLUMN content_tsv DROP EXPRESSION;",
    "ALTER TABLE public.document_chunks ALTER COLUMN content_tsv SET DEFAULT to_tsvector('simple', '');",
    """
    ALTER TABLE public.document_chunks
        ADD COLUMN embedding_space_id uuid NOT NULL DEFAULT '01930000-0000-7000-8000-000000000901'::uuid,
        ADD COLUMN embedding_dimension integer NOT NULL DEFAULT 1024;
    """,
    """
    ALTER TABLE public.document_chunks
        ADD CONSTRAINT ck_chunk_embedding_dims CHECK (vector_dims(embedding) = embedding_dimension),
        ADD CONSTRAINT fk_chunk_embedding_space FOREIGN KEY (embedding_space_id, embedding_dimension)
            REFERENCES public.embedding_spaces(id, dimension) ON DELETE RESTRICT;
    """,
    "ALTER TABLE public.document_builds ADD COLUMN is_selected boolean NOT NULL DEFAULT false;",
    "UPDATE public.document_builds SET is_selected = true WHERE status = 'published';",
    """
    CREATE UNIQUE INDEX uq_builds_selected_ver_gen
        ON public.document_builds (tenant_id, project_id, version_id, generation_id)
        WHERE is_selected = true;
    """,
    """
    ALTER TABLE public.index_generations
        ADD COLUMN tokenizer_version varchar(64) NOT NULL DEFAULT 'auto_tok_v1',
        ADD COLUMN watermark_at timestamptz NULL;
    """,
    # 2. Shadow generation rebuild tracking
    """
    CREATE TABLE public.index_rebuilds (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        source_generation_id uuid NOT NULL,
        target_generation_id uuid NOT NULL,
        action varchar(24) NOT NULL DEFAULT 'rebuild' CHECK (action IN ('rebuild', 'switch_back')),
        status varchar(24) NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
        total_docs integer NOT NULL DEFAULT 0 CHECK (total_docs >= 0),
        built_docs integer NOT NULL DEFAULT 0 CHECK (built_docs >= 0),
        error_code varchar(64) NULL,
        error_message text NULL,
        requested_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        finished_at timestamptz NULL,
        CONSTRAINT fk_rebuild_kb FOREIGN KEY (tenant_id, project_id, kb_id)
            REFERENCES public.knowledge_bases(tenant_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT fk_rebuild_src_gen FOREIGN KEY (tenant_id, project_id, kb_id, source_generation_id)
            REFERENCES public.index_generations(tenant_id, project_id, kb_id, id) ON DELETE RESTRICT,
        CONSTRAINT fk_rebuild_tgt_gen FOREIGN KEY (tenant_id, project_id, kb_id, target_generation_id)
            REFERENCES public.index_generations(tenant_id, project_id, kb_id, id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE UNIQUE INDEX uq_index_rebuilds_active_kb
        ON public.index_rebuilds (kb_id)
        WHERE status IN ('queued', 'running');
    """,
    "CREATE INDEX idx_index_rebuilds_claim ON public.index_rebuilds (status, created_at);",
    # 3. Model profiles, tenant grants, project AI settings
    """
    CREATE TABLE public.model_profiles (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        name varchar(120) NOT NULL UNIQUE,
        provider varchar(32) NOT NULL
            CHECK (provider IN ('fake', 'deepseek', 'qwen', 'ollama', 'openai_compatible')),
        model_revision varchar(128) NOT NULL,
        model_type varchar(24) NOT NULL CHECK (model_type IN ('chat', 'embedding', 'reranker')),
        endpoint_class varchar(24) NOT NULL DEFAULT 'mock'
            CHECK (endpoint_class IN ('mock', 'cloud_public', 'intranet', 'custom_blocked')),
        base_url text NOT NULL DEFAULT '',
        credential_ref varchar(128) NOT NULL DEFAULT '',
        capabilities jsonb NOT NULL DEFAULT '{}'::jsonb,
        embedding_dimension integer NULL CHECK (embedding_dimension IS NULL OR embedding_dimension > 0),
        embedding_space_id uuid NULL REFERENCES public.embedding_spaces(id) ON DELETE RESTRICT,
        supports_hard_budget boolean NOT NULL DEFAULT true,
        max_input_tokens integer NOT NULL DEFAULT 8192 CHECK (max_input_tokens > 0),
        max_output_tokens integer NOT NULL DEFAULT 2048 CHECK (max_output_tokens >= 0),
        input_cost_per_1k_micro bigint NOT NULL DEFAULT 100 CHECK (input_cost_per_1k_micro >= 0),
        output_cost_per_1k_micro bigint NOT NULL DEFAULT 200 CHECK (output_cost_per_1k_micro >= 0),
        data_region varchar(32) NOT NULL DEFAULT 'cn-local',
        max_allowed_data_class varchar(24) NOT NULL DEFAULT 'confidential'
            CHECK (max_allowed_data_class IN ('public', 'internal', 'confidential')),
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    """,
    """
    INSERT INTO public.model_profiles (
        id, name, provider, model_revision, model_type, endpoint_class, base_url,
        embedding_dimension, embedding_space_id, supports_hard_budget,
        max_input_tokens, max_output_tokens, input_cost_per_1k_micro, output_cost_per_1k_micro,
        data_region, max_allowed_data_class, enabled
    )
    VALUES
        (
            '01930000-0000-7000-8000-000000000801'::uuid,
            'fake-chat-default', 'fake', 'fake-chat-v1', 'chat', 'mock', '',
            NULL, NULL, true, 8192, 1024, 100, 200, 'cn-local', 'confidential', true
        ),
        (
            '01930000-0000-7000-8000-000000000802'::uuid,
            'fake-embed-1024-default', 'fake', 'fake-model-v1', 'embedding', 'mock', '',
            1024, '01930000-0000-7000-8000-000000000901'::uuid, true,
            8192, 0, 50, 0, 'cn-local', 'confidential', true
        ),
        (
            '01930000-0000-7000-8000-000000000803'::uuid,
            'fake-rerank-default', 'fake', 'fake-rerank-v1', 'reranker', 'mock', '',
            NULL, NULL, true, 4096, 0, 40, 0, 'cn-local', 'confidential', true
        ),
        (
            '01930000-0000-7000-8000-000000000804'::uuid,
            'fake-embed-1536', 'fake', 'fake-embed-1536-v1', 'embedding', 'mock', '',
            1536, '01930000-0000-7000-8000-000000000902'::uuid, true,
            8192, 0, 60, 0, 'cn-local', 'confidential', true
        ),
        (
            '01930000-0000-7000-8000-000000000805'::uuid,
            'fake-embed-3072', 'fake', 'fake-embed-3072-v1', 'embedding', 'mock', '',
            3072, '01930000-0000-7000-8000-000000000903'::uuid, true,
            8192, 0, 80, 0, 'cn-local', 'confidential', true
        )
    ON CONFLICT (id) DO NOTHING;
    """,
    """
    CREATE TABLE public.tenant_model_grants (
        tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        profile_id uuid NOT NULL REFERENCES public.model_profiles(id) ON DELETE RESTRICT,
        allowed_data_class varchar(24) NOT NULL DEFAULT 'confidential'
            CHECK (allowed_data_class IN ('public', 'internal', 'confidential')),
        allowed_regions text[] NOT NULL DEFAULT ARRAY['cn-local']::text[],
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, profile_id)
    );
    """,
    """
    CREATE TABLE public.project_ai_settings (
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        chat_profile_id uuid NOT NULL,
        embedding_profile_id uuid NOT NULL,
        reranker_profile_id uuid NULL,
        max_data_class varchar(24) NOT NULL DEFAULT 'confidential'
            CHECK (max_data_class IN ('public', 'internal', 'confidential')),
        hard_budget_enabled boolean NOT NULL DEFAULT true,
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        updated_by uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
        updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, project_id),
        CONSTRAINT fk_pai_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE CASCADE,
        CONSTRAINT fk_pai_chat_grant FOREIGN KEY (tenant_id, chat_profile_id)
            REFERENCES public.tenant_model_grants(tenant_id, profile_id) ON DELETE RESTRICT,
        CONSTRAINT fk_pai_embed_grant FOREIGN KEY (tenant_id, embedding_profile_id)
            REFERENCES public.tenant_model_grants(tenant_id, profile_id) ON DELETE RESTRICT,
        CONSTRAINT fk_pai_rerank_grant FOREIGN KEY (tenant_id, reranker_profile_id)
            REFERENCES public.tenant_model_grants(tenant_id, profile_id) ON DELETE RESTRICT
    );
    """,
    # 4. Hard daily budgets, model call ledger, concurrency slots
    """
    CREATE TABLE public.tenant_daily_budgets (
        tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        budget_date date NOT NULL,
        limit_tokens bigint NULL CHECK (limit_tokens IS NULL OR limit_tokens >= 0),
        reserved_tokens bigint NOT NULL DEFAULT 0 CHECK (reserved_tokens >= 0),
        spent_tokens bigint NOT NULL DEFAULT 0 CHECK (spent_tokens >= 0),
        limit_cost_micro bigint NULL CHECK (limit_cost_micro IS NULL OR limit_cost_micro >= 0),
        reserved_cost_micro bigint NOT NULL DEFAULT 0 CHECK (reserved_cost_micro >= 0),
        spent_cost_micro bigint NOT NULL DEFAULT 0 CHECK (spent_cost_micro >= 0),
        updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, budget_date)
    );
    """,
    """
    CREATE TABLE public.model_call_records (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        request_id varchar(64) NOT NULL,
        call_seq integer NOT NULL CHECK (call_seq >= 1),
        profile_id uuid NOT NULL REFERENCES public.model_profiles(id) ON DELETE RESTRICT,
        budget_date date NOT NULL,
        call_kind varchar(24) NOT NULL CHECK (call_kind IN ('doc_embed', 'query_embed', 'rerank', 'chat', 'rewrite')),
        status varchar(24) NOT NULL
            CHECK (status IN ('reserved', 'settled', 'released', 'unknown', 'failed')),
        reserved_tokens bigint NOT NULL DEFAULT 0 CHECK (reserved_tokens >= 0),
        reserved_cost_micro bigint NOT NULL DEFAULT 0 CHECK (reserved_cost_micro >= 0),
        settled_tokens bigint NOT NULL DEFAULT 0 CHECK (settled_tokens >= 0),
        settled_cost_micro bigint NOT NULL DEFAULT 0 CHECK (settled_cost_micro >= 0),
        model_revision varchar(128) NULL,
        latency_ms integer NULL,
        error_code varchar(64) NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, request_id, call_seq),
        CONSTRAINT fk_mcr_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE public.usage_ledger_events (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        call_record_id uuid NOT NULL REFERENCES public.model_call_records(id) ON DELETE CASCADE,
        event_seq integer NOT NULL CHECK (event_seq >= 1),
        event_type varchar(24) NOT NULL
            CHECK (event_type IN ('reserve', 'settle', 'release', 'mark_unknown', 'reconcile')),
        delta_tokens bigint NOT NULL,
        delta_cost_micro bigint NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (call_record_id, event_seq)
    );
    """,
    """
    CREATE TABLE public.concurrency_slots (
        tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        pool_type varchar(24) NOT NULL CHECK (pool_type IN ('qa_online', 'ingestion_worker')),
        slot_no integer NOT NULL CHECK (slot_no >= 1),
        holder_id text NULL,
        lease_until timestamptz NULL,
        updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, pool_type, slot_no)
    );
    """,
    # 5. Private conversations, messages & citations
    """
    CREATE TABLE public.conversations (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        owner_user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        session_type varchar(24) NOT NULL DEFAULT 'kb_rag' CHECK (session_type IN ('kb_rag', 'text2sql')),
        title varchar(255) NOT NULL DEFAULT '',
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, owner_user_id, id),
        CONSTRAINT fk_conv_kb FOREIGN KEY (tenant_id, project_id, kb_id)
            REFERENCES public.knowledge_bases(tenant_id, project_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_conversations_owner ON public.conversations (tenant_id, project_id, owner_user_id, updated_at DESC, id DESC);",
    """
    CREATE TABLE public.messages (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        conversation_id uuid NOT NULL,
        owner_user_id uuid NOT NULL,
        role varchar(16) NOT NULL CHECK (role IN ('user', 'assistant')),
        status varchar(32) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'insufficient_evidence', 'source_withdrawn')),
        content text NULL,
        rewritten_query_hash varchar(64) NULL,
        rewrite_dependency_message_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
        model_revision varchar(128) NULL,
        prompt_version varchar(64) NULL,
        retrieval_config_hash varchar(64) NULL,
        degraded_mode varchar(64) NULL,
        request_id varchar(64) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, owner_user_id, id),
        CONSTRAINT fk_msg_conv FOREIGN KEY (tenant_id, project_id, owner_user_id, conversation_id)
            REFERENCES public.conversations(tenant_id, project_id, owner_user_id, id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX idx_messages_conv_order ON public.messages (conversation_id, created_at ASC, id ASC);",
    "CREATE INDEX idx_messages_rewrite_deps ON public.messages USING gin (rewrite_dependency_message_ids);",
    """
    CREATE TABLE public.message_sources (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        conversation_id uuid NOT NULL,
        owner_user_id uuid NOT NULL,
        message_id uuid NOT NULL,
        citation_label varchar(16) NOT NULL,
        document_id uuid NOT NULL,
        version_id uuid NOT NULL,
        chunk_id uuid NULL REFERENCES public.document_chunks(id) ON DELETE SET NULL,
        version_no integer NOT NULL CHECK (version_no >= 1),
        page_start integer NULL,
        page_end integer NULL,
        section_path text NOT NULL DEFAULT '',
        display_name varchar(255) NOT NULL,
        category varchar(64) NOT NULL DEFAULT 'general',
        tags text[] NOT NULL DEFAULT ARRAY[]::text[],
        effective_from timestamptz NULL,
        effective_to timestamptz NULL,
        excerpt text NULL,
        source_state varchar(24) NOT NULL DEFAULT 'active'
            CHECK (source_state IN ('active', 'superseded', 'withdrawn', 'expired')),
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_ms_msg FOREIGN KEY (tenant_id, project_id, owner_user_id, message_id)
            REFERENCES public.messages(tenant_id, project_id, owner_user_id, id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX idx_message_sources_doc ON public.message_sources (tenant_id, project_id, document_id);",
    "CREATE INDEX idx_message_sources_msg ON public.message_sources (message_id, citation_label);",
    # 6. Grants on new M3 tables
    "GRANT SELECT ON public.model_profiles TO automind_api, automind_worker;",
    "GRANT SELECT, INSERT, UPDATE ON public.model_profiles TO automind_api;",
    """
    GRANT SELECT, INSERT, UPDATE ON
        public.index_rebuilds,
        public.tenant_model_grants,
        public.project_ai_settings,
        public.tenant_daily_budgets,
        public.model_call_records,
        public.usage_ledger_events,
        public.concurrency_slots,
        public.conversations,
        public.messages,
        public.message_sources
        TO automind_api;
    """,
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.index_rebuilds,
        public.tenant_model_grants,
        public.project_ai_settings,
        public.tenant_daily_budgets,
        public.model_call_records,
        public.usage_ledger_events,
        public.concurrency_slots,
        public.conversations,
        public.messages,
        public.message_sources
        TO automind_worker;
    """,
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.index_rebuilds,
        public.model_profiles,
        public.tenant_model_grants,
        public.project_ai_settings,
        public.tenant_daily_budgets,
        public.model_call_records,
        public.usage_ledger_events,
        public.concurrency_slots,
        public.conversations,
        public.messages,
        public.message_sources
        TO automind_definer;
    """,
    # 7. Enable & FORCE RLS on all 11 new M3 tables
    "ALTER TABLE public.index_rebuilds ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.index_rebuilds FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.model_profiles ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.model_profiles FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_model_grants ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_model_grants FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.project_ai_settings ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.project_ai_settings FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_daily_budgets ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_daily_budgets FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.model_call_records ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.model_call_records FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.usage_ledger_events ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.usage_ledger_events FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.concurrency_slots ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.concurrency_slots FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.conversations FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.messages ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.messages FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.message_sources ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.message_sources FORCE ROW LEVEL SECURITY;",
    # Definer policies
    "CREATE POLICY p_definer_index_rebuilds ON public.index_rebuilds FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_model_profiles ON public.model_profiles FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_tmg ON public.tenant_model_grants FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_pai ON public.project_ai_settings FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_tdb ON public.tenant_daily_budgets FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_mcr ON public.model_call_records FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_ule ON public.usage_ledger_events FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_slots ON public.concurrency_slots FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_conv ON public.conversations FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_msg ON public.messages FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_ms ON public.message_sources FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    # API & Worker policies on model_profiles
    "CREATE POLICY p_api_model_profiles_read ON public.model_profiles FOR SELECT TO automind_api USING (true);",
    """
    CREATE POLICY p_api_model_profiles_write ON public.model_profiles
        FOR ALL TO automind_api
        USING (current_setting('app.is_platform_admin', true) = 'true')
        WITH CHECK (current_setting('app.is_platform_admin', true) = 'true');
    """,
    "CREATE POLICY p_worker_model_profiles_read ON public.model_profiles FOR SELECT TO automind_worker USING (true);",
    # Tenant-scoped policies for tenant_model_grants, tenant_daily_budgets, concurrency_slots
    """
    CREATE POLICY p_api_tmg_scope ON public.tenant_model_grants
        FOR ALL TO automind_api
        USING (
            current_setting('app.is_platform_admin', true) = 'true'
            OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )
        WITH CHECK (
            current_setting('app.is_platform_admin', true) = 'true'
            OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_tmg_scope ON public.tenant_model_grants
        FOR ALL TO automind_worker
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_api_tdb_scope ON public.tenant_daily_budgets
        FOR ALL TO automind_api
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_worker_tdb_scope ON public.tenant_daily_budgets
        FOR ALL TO automind_worker
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_api_slots_scope ON public.concurrency_slots
        FOR ALL TO automind_api
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_worker_slots_scope ON public.concurrency_slots
        FOR ALL TO automind_worker
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
    """,
    # Project-scoped policies for index_rebuilds, project_ai_settings, model_call_records, usage_ledger_events
    """
    CREATE POLICY p_api_rebuilds_scope ON public.index_rebuilds
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_rebuilds_scope ON public.index_rebuilds
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_pai_scope ON public.project_ai_settings
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_pai_scope ON public.project_ai_settings
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_mcr_scope ON public.model_call_records
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_mcr_scope ON public.model_call_records
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_ule_scope ON public.usage_ledger_events
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_ule_scope ON public.usage_ledger_events
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    # Strict private-owner RLS on conversations, messages, message_sources
    """
    CREATE POLICY p_api_conv_owner ON public.conversations
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_msg_owner ON public.messages
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_ms_owner ON public.message_sources
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_conv_scope ON public.conversations
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_msg_scope ON public.messages
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_worker_ms_scope ON public.message_sources
        FOR ALL TO automind_worker
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    # 8. Restricted SECURITY DEFINER functions for budgets, slots, rebuild claim, and withdrawal propagation
    """
    CREATE FUNCTION public.app_reserve_tenant_budget(
        p_tenant_id uuid,
        p_project_id uuid,
        p_request_id varchar,
        p_call_seq integer,
        p_profile_id uuid,
        p_call_kind varchar,
        p_budget_date date,
        p_reserve_tokens bigint,
        p_reserve_cost_micro bigint,
        p_hard_budget boolean
    )
    RETURNS TABLE (
        allowed boolean,
        call_record_id uuid,
        reason text
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_budget public.tenant_daily_budgets%ROWTYPE;
        v_rec public.model_call_records%ROWTYPE;
        v_new_id uuid;
    BEGIN
        SELECT *
        INTO v_rec
        FROM public.model_call_records AS mcr
        WHERE mcr.tenant_id = p_tenant_id
          AND mcr.project_id = p_project_id
          AND mcr.request_id = p_request_id
          AND mcr.call_seq = p_call_seq
        FOR UPDATE;

        IF FOUND THEN
            IF v_rec.status = 'reserved' THEN
                RETURN QUERY SELECT true, v_rec.id, 'REPLAY_RESERVED'::text;
            ELSIF v_rec.status = 'settled' THEN
                RETURN QUERY SELECT true, v_rec.id, 'ALREADY_SETTLED'::text;
            ELSE
                RETURN QUERY SELECT false, v_rec.id, ('CALL_ALREADY_' || upper(v_rec.status))::text;
            END IF;
            RETURN;
        END IF;

        IF p_hard_budget THEN
            SELECT *
            INTO v_budget
            FROM public.tenant_daily_budgets AS b
            WHERE b.tenant_id = p_tenant_id
              AND b.budget_date = p_budget_date
            FOR UPDATE;

            IF NOT FOUND THEN
                RETURN QUERY SELECT false, NULL::uuid, 'QUOTA_EXCEEDED'::text;
                RETURN;
            END IF;

            IF v_budget.limit_tokens IS NOT NULL
               AND (v_budget.reserved_tokens + v_budget.spent_tokens + p_reserve_tokens > v_budget.limit_tokens) THEN
                RETURN QUERY SELECT false, NULL::uuid, 'QUOTA_EXCEEDED'::text;
                RETURN;
            END IF;

            IF v_budget.limit_cost_micro IS NOT NULL
               AND (v_budget.reserved_cost_micro + v_budget.spent_cost_micro + p_reserve_cost_micro > v_budget.limit_cost_micro) THEN
                RETURN QUERY SELECT false, NULL::uuid, 'QUOTA_EXCEEDED'::text;
                RETURN;
            END IF;

            UPDATE public.tenant_daily_budgets
            SET reserved_tokens = reserved_tokens + p_reserve_tokens,
                reserved_cost_micro = reserved_cost_micro + p_reserve_cost_micro,
                updated_at = now()
            WHERE tenant_id = p_tenant_id
              AND budget_date = p_budget_date;
        ELSE
            INSERT INTO public.tenant_daily_budgets (
                tenant_id, budget_date, limit_tokens, limit_cost_micro,
                reserved_tokens, reserved_cost_micro
            )
            VALUES (
                p_tenant_id, p_budget_date, NULL, NULL,
                p_reserve_tokens, p_reserve_cost_micro
            )
            ON CONFLICT (tenant_id, budget_date) DO UPDATE
            SET reserved_tokens = public.tenant_daily_budgets.reserved_tokens + EXCLUDED.reserved_tokens,
                reserved_cost_micro = public.tenant_daily_budgets.reserved_cost_micro + EXCLUDED.reserved_cost_micro,
                updated_at = now();
        END IF;

        v_new_id := gen_random_uuid();
        INSERT INTO public.model_call_records (
            id, tenant_id, project_id, request_id, call_seq, profile_id,
            budget_date, call_kind, status, reserved_tokens, reserved_cost_micro
        ) VALUES (
            v_new_id, p_tenant_id, p_project_id, p_request_id, p_call_seq, p_profile_id,
            p_budget_date, p_call_kind, 'reserved', p_reserve_tokens, p_reserve_cost_micro
        );

        INSERT INTO public.usage_ledger_events (
            tenant_id, project_id, call_record_id, event_seq, event_type,
            delta_tokens, delta_cost_micro
        ) VALUES (
            p_tenant_id, p_project_id, v_new_id, 1, 'reserve',
            p_reserve_tokens, p_reserve_cost_micro
        );

        RETURN QUERY SELECT true, v_new_id, 'RESERVED'::text;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_reserve_tenant_budget(uuid, uuid, varchar, integer, uuid, varchar, date, bigint, bigint, boolean) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_reserve_tenant_budget(uuid, uuid, varchar, integer, uuid, varchar, date, bigint, bigint, boolean) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_reserve_tenant_budget(uuid, uuid, varchar, integer, uuid, varchar, date, bigint, bigint, boolean) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_settle_tenant_budget(
        p_call_record_id uuid,
        p_actual_tokens bigint,
        p_actual_cost_micro bigint,
        p_model_revision varchar DEFAULT NULL,
        p_latency_ms integer DEFAULT NULL
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_rec public.model_call_records%ROWTYPE;
        v_next_seq integer;
    BEGIN
        SELECT *
        INTO v_rec
        FROM public.model_call_records
        WHERE id = p_call_record_id
        FOR UPDATE;

        IF NOT FOUND THEN
            RETURN false;
        END IF;

        IF v_rec.status IN ('settled', 'released') THEN
            RETURN true;
        END IF;

        SELECT COALESCE(MAX(event_seq), 0) + 1
        INTO v_next_seq
        FROM public.usage_ledger_events
        WHERE call_record_id = v_rec.id;

        UPDATE public.tenant_daily_budgets
        SET reserved_tokens = GREATEST(0, reserved_tokens - v_rec.reserved_tokens),
            reserved_cost_micro = GREATEST(0, reserved_cost_micro - v_rec.reserved_cost_micro),
            spent_tokens = spent_tokens + p_actual_tokens,
            spent_cost_micro = spent_cost_micro + p_actual_cost_micro,
            updated_at = now()
        WHERE tenant_id = v_rec.tenant_id
          AND budget_date = v_rec.budget_date;

        UPDATE public.model_call_records
        SET status = 'settled',
            settled_tokens = p_actual_tokens,
            settled_cost_micro = p_actual_cost_micro,
            model_revision = COALESCE(p_model_revision, model_revision),
            latency_ms = COALESCE(p_latency_ms, latency_ms),
            updated_at = now()
        WHERE id = v_rec.id;

        INSERT INTO public.usage_ledger_events (
            tenant_id, project_id, call_record_id, event_seq, event_type,
            delta_tokens, delta_cost_micro
        ) VALUES (
            v_rec.tenant_id, v_rec.project_id, v_rec.id, v_next_seq, 'settle',
            p_actual_tokens - v_rec.reserved_tokens,
            p_actual_cost_micro - v_rec.reserved_cost_micro
        );

        RETURN true;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_settle_tenant_budget(uuid, bigint, bigint, varchar, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_settle_tenant_budget(uuid, bigint, bigint, varchar, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_settle_tenant_budget(uuid, bigint, bigint, varchar, integer) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_release_tenant_budget(
        p_call_record_id uuid,
        p_error_code varchar DEFAULT NULL
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_rec public.model_call_records%ROWTYPE;
        v_next_seq integer;
    BEGIN
        SELECT *
        INTO v_rec
        FROM public.model_call_records
        WHERE id = p_call_record_id
        FOR UPDATE;

        IF NOT FOUND THEN
            RETURN false;
        END IF;

        IF v_rec.status IN ('released', 'settled') THEN
            RETURN true;
        END IF;

        SELECT COALESCE(MAX(event_seq), 0) + 1
        INTO v_next_seq
        FROM public.usage_ledger_events
        WHERE call_record_id = v_rec.id;

        UPDATE public.tenant_daily_budgets
        SET reserved_tokens = GREATEST(0, reserved_tokens - v_rec.reserved_tokens),
            reserved_cost_micro = GREATEST(0, reserved_cost_micro - v_rec.reserved_cost_micro),
            updated_at = now()
        WHERE tenant_id = v_rec.tenant_id
          AND budget_date = v_rec.budget_date;

        UPDATE public.model_call_records
        SET status = 'released',
            error_code = COALESCE(p_error_code, error_code),
            updated_at = now()
        WHERE id = v_rec.id;

        INSERT INTO public.usage_ledger_events (
            tenant_id, project_id, call_record_id, event_seq, event_type,
            delta_tokens, delta_cost_micro
        ) VALUES (
            v_rec.tenant_id, v_rec.project_id, v_rec.id, v_next_seq, 'release',
            -v_rec.reserved_tokens, -v_rec.reserved_cost_micro
        );

        RETURN true;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_release_tenant_budget(uuid, varchar) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_release_tenant_budget(uuid, varchar) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_release_tenant_budget(uuid, varchar) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_mark_budget_unknown(
        p_call_record_id uuid,
        p_error_code varchar DEFAULT 'DEADLINE_EXCEEDED'
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_rec public.model_call_records%ROWTYPE;
        v_next_seq integer;
    BEGIN
        SELECT *
        INTO v_rec
        FROM public.model_call_records
        WHERE id = p_call_record_id
        FOR UPDATE;

        IF NOT FOUND OR v_rec.status <> 'reserved' THEN
            RETURN false;
        END IF;

        SELECT COALESCE(MAX(event_seq), 0) + 1
        INTO v_next_seq
        FROM public.usage_ledger_events
        WHERE call_record_id = v_rec.id;

        UPDATE public.model_call_records
        SET status = 'unknown',
            error_code = p_error_code,
            updated_at = now()
        WHERE id = v_rec.id;

        INSERT INTO public.usage_ledger_events (
            tenant_id, project_id, call_record_id, event_seq, event_type,
            delta_tokens, delta_cost_micro
        ) VALUES (
            v_rec.tenant_id, v_rec.project_id, v_rec.id, v_next_seq, 'mark_unknown',
            0, 0
        );

        RETURN true;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_mark_budget_unknown(uuid, varchar) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_mark_budget_unknown(uuid, varchar) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_mark_budget_unknown(uuid, varchar) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_reconcile_budget_unknown(
        p_call_record_id uuid,
        p_actual_tokens bigint DEFAULT 0,
        p_actual_cost_micro bigint DEFAULT 0
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_rec public.model_call_records%ROWTYPE;
        v_next_seq integer;
    BEGIN
        SELECT *
        INTO v_rec
        FROM public.model_call_records
        WHERE id = p_call_record_id
        FOR UPDATE;

        IF NOT FOUND THEN
            RETURN false;
        END IF;

        IF v_rec.status IN ('settled', 'released') THEN
            RETURN true;
        END IF;

        SELECT COALESCE(MAX(event_seq), 0) + 1
        INTO v_next_seq
        FROM public.usage_ledger_events
        WHERE call_record_id = v_rec.id;

        UPDATE public.tenant_daily_budgets
        SET reserved_tokens = GREATEST(0, reserved_tokens - v_rec.reserved_tokens),
            reserved_cost_micro = GREATEST(0, reserved_cost_micro - v_rec.reserved_cost_micro),
            spent_tokens = spent_tokens + p_actual_tokens,
            spent_cost_micro = spent_cost_micro + p_actual_cost_micro,
            updated_at = now()
        WHERE tenant_id = v_rec.tenant_id
          AND budget_date = v_rec.budget_date;

        UPDATE public.model_call_records
        SET status = CASE WHEN p_actual_tokens = 0 AND p_actual_cost_micro = 0 THEN 'released' ELSE 'settled' END,
            settled_tokens = p_actual_tokens,
            settled_cost_micro = p_actual_cost_micro,
            updated_at = now()
        WHERE id = v_rec.id;

        INSERT INTO public.usage_ledger_events (
            tenant_id, project_id, call_record_id, event_seq, event_type,
            delta_tokens, delta_cost_micro
        ) VALUES (
            v_rec.tenant_id, v_rec.project_id, v_rec.id, v_next_seq, 'reconcile',
            p_actual_tokens - v_rec.reserved_tokens,
            p_actual_cost_micro - v_rec.reserved_cost_micro
        );

        RETURN true;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_reconcile_budget_unknown(uuid, bigint, bigint) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_reconcile_budget_unknown(uuid, bigint, bigint) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_reconcile_budget_unknown(uuid, bigint, bigint) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_acquire_concurrency_slot(
        p_tenant_id uuid,
        p_pool_type varchar,
        p_max_slots integer,
        p_holder_id text,
        p_lease_seconds integer DEFAULT 60
    )
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_slot integer;
    BEGIN
        INSERT INTO public.concurrency_slots (tenant_id, pool_type, slot_no)
        SELECT p_tenant_id, p_pool_type, s
        FROM generate_series(1, p_max_slots) AS s
        ON CONFLICT (tenant_id, pool_type, slot_no) DO NOTHING;

        SELECT cs.slot_no
        INTO v_slot
        FROM public.concurrency_slots AS cs
        WHERE cs.tenant_id = p_tenant_id
          AND cs.pool_type = p_pool_type
          AND cs.slot_no <= p_max_slots
          AND (cs.holder_id IS NULL OR cs.lease_until IS NULL OR cs.lease_until < now())
        ORDER BY cs.slot_no ASC
        FOR UPDATE OF cs SKIP LOCKED
        LIMIT 1;

        IF NOT FOUND THEN
            RETURN NULL;
        END IF;

        UPDATE public.concurrency_slots
        SET holder_id = p_holder_id,
            lease_until = now() + make_interval(secs => p_lease_seconds),
            updated_at = now()
        WHERE tenant_id = p_tenant_id
          AND pool_type = p_pool_type
          AND slot_no = v_slot;

        RETURN v_slot;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_acquire_concurrency_slot(uuid, varchar, integer, text, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_acquire_concurrency_slot(uuid, varchar, integer, text, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_acquire_concurrency_slot(uuid, varchar, integer, text, integer) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_release_concurrency_slot(
        p_tenant_id uuid,
        p_pool_type varchar,
        p_slot_no integer,
        p_holder_id text
    )
    RETURNS void
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        UPDATE public.concurrency_slots
        SET holder_id = NULL,
            lease_until = NULL,
            updated_at = now()
        WHERE tenant_id = p_tenant_id
          AND pool_type = p_pool_type
          AND slot_no = p_slot_no
          AND holder_id = p_holder_id;
    $$;
    """,
    "ALTER FUNCTION public.app_release_concurrency_slot(uuid, varchar, integer, text) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_release_concurrency_slot(uuid, varchar, integer, text) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_release_concurrency_slot(uuid, varchar, integer, text) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_claim_next_rebuild()
    RETURNS TABLE (
        rebuild_id uuid,
        tenant_id uuid,
        project_id uuid,
        kb_id uuid,
        source_generation_id uuid,
        target_generation_id uuid,
        action varchar,
        embedding_space_id uuid,
        embedding_dimension integer,
        model_name varchar,
        tokenizer_version varchar
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_row public.index_rebuilds%ROWTYPE;
    BEGIN
        SELECT ir.*
        INTO v_row
        FROM public.index_rebuilds AS ir
        WHERE ir.status = 'queued'
        ORDER BY ir.created_at ASC, ir.id ASC
        FOR UPDATE OF ir SKIP LOCKED
        LIMIT 1;

        IF NOT FOUND THEN
            RETURN;
        END IF;

        UPDATE public.index_rebuilds
        SET status = 'running',
            updated_at = now()
        WHERE id = v_row.id;

        RETURN QUERY
        SELECT
            v_row.id,
            v_row.tenant_id,
            v_row.project_id,
            v_row.kb_id,
            v_row.source_generation_id,
            v_row.target_generation_id,
            v_row.action,
            ig.embedding_space_id,
            es.dimension,
            es.model_name,
            ig.tokenizer_version
        FROM public.index_generations AS ig
        JOIN public.embedding_spaces AS es ON es.id = ig.embedding_space_id
        WHERE ig.id = v_row.target_generation_id
          AND ig.tenant_id = v_row.tenant_id
          AND ig.project_id = v_row.project_id;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_claim_next_rebuild() OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_claim_next_rebuild() FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_claim_next_rebuild() TO automind_worker;",
    """
    CREATE FUNCTION public.app_propagate_document_withdrawal(
        p_tenant_id uuid,
        p_project_id uuid,
        p_document_id uuid
    )
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_direct_ids uuid[];
        v_all_ids uuid[];
        v_count integer;
    BEGIN
        WITH direct_msgs AS (
            UPDATE public.message_sources AS ms
            SET source_state = 'withdrawn',
                excerpt = NULL
            WHERE ms.tenant_id = p_tenant_id
              AND ms.project_id = p_project_id
              AND ms.document_id = p_document_id
              AND (ms.source_state <> 'withdrawn' OR ms.excerpt IS NOT NULL)
            RETURNING ms.message_id
        )
        SELECT COALESCE(array_agg(DISTINCT message_id), ARRAY[]::uuid[])
        INTO v_direct_ids
        FROM direct_msgs;

        IF cardinality(v_direct_ids) = 0 THEN
            RETURN 0;
        END IF;

        WITH RECURSIVE impacted(id) AS (
            SELECT DISTINCT unnest(v_direct_ids)
            UNION
            SELECT m.id
            FROM public.messages AS m
            JOIN impacted AS i ON i.id = ANY(m.rewrite_dependency_message_ids)
            WHERE m.tenant_id = p_tenant_id
              AND m.project_id = p_project_id
        )
        SELECT COALESCE(array_agg(DISTINCT id), ARRAY[]::uuid[])
        INTO v_all_ids
        FROM impacted;

        UPDATE public.messages AS m
        SET status = 'source_withdrawn',
            content = NULL
        WHERE m.tenant_id = p_tenant_id
          AND m.project_id = p_project_id
          AND m.id = ANY(v_all_ids);

        GET DIAGNOSTICS v_count = ROW_COUNT;

        UPDATE public.message_sources AS ms
        SET source_state = 'withdrawn',
            excerpt = NULL
        WHERE ms.tenant_id = p_tenant_id
          AND ms.project_id = p_project_id
          AND ms.message_id = ANY(v_all_ids);

        RETURN v_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_propagate_document_withdrawal(uuid, uuid, uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_propagate_document_withdrawal(uuid, uuid, uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_propagate_document_withdrawal(uuid, uuid, uuid) TO automind_api, automind_worker;",
)


DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP FUNCTION IF EXISTS public.app_propagate_document_withdrawal(uuid, uuid, uuid);",
    "DROP FUNCTION IF EXISTS public.app_claim_next_rebuild();",
    "DROP FUNCTION IF EXISTS public.app_release_concurrency_slot(uuid, varchar, integer, text);",
    "DROP FUNCTION IF EXISTS public.app_acquire_concurrency_slot(uuid, varchar, integer, text, integer);",
    "DROP FUNCTION IF EXISTS public.app_reconcile_budget_unknown(uuid, bigint, bigint);",
    "DROP FUNCTION IF EXISTS public.app_mark_budget_unknown(uuid, varchar);",
    "DROP FUNCTION IF EXISTS public.app_release_tenant_budget(uuid, varchar);",
    "DROP FUNCTION IF EXISTS public.app_settle_tenant_budget(uuid, bigint, bigint, varchar, integer);",
    "DROP FUNCTION IF EXISTS public.app_reserve_tenant_budget(uuid, uuid, varchar, integer, uuid, varchar, date, bigint, bigint, boolean);",
    "DROP TABLE IF EXISTS public.message_sources CASCADE;",
    "DROP TABLE IF EXISTS public.messages CASCADE;",
    "DROP TABLE IF EXISTS public.conversations CASCADE;",
    "DROP TABLE IF EXISTS public.concurrency_slots CASCADE;",
    "DROP TABLE IF EXISTS public.usage_ledger_events CASCADE;",
    "DROP TABLE IF EXISTS public.model_call_records CASCADE;",
    "DROP TABLE IF EXISTS public.tenant_daily_budgets CASCADE;",
    "DROP TABLE IF EXISTS public.project_ai_settings CASCADE;",
    "DROP TABLE IF EXISTS public.tenant_model_grants CASCADE;",
    "DROP TABLE IF EXISTS public.model_profiles CASCADE;",
    "DROP TABLE IF EXISTS public.index_rebuilds CASCADE;",
    """
    ALTER TABLE public.index_generations
        DROP COLUMN IF EXISTS watermark_at,
        DROP COLUMN IF EXISTS tokenizer_version;
    """,
    "DROP INDEX IF EXISTS public.uq_builds_selected_ver_gen;",
    "ALTER TABLE public.document_builds DROP COLUMN IF EXISTS is_selected;",
    "DELETE FROM public.document_chunks WHERE embedding_dimension <> 1024;",
    "ALTER TABLE public.document_chunks DROP CONSTRAINT IF EXISTS fk_chunk_embedding_space;",
    "ALTER TABLE public.document_chunks DROP CONSTRAINT IF EXISTS ck_chunk_embedding_dims;",
    """
    ALTER TABLE public.document_chunks
        DROP COLUMN IF EXISTS embedding_dimension,
        DROP COLUMN IF EXISTS embedding_space_id;
    """,
    "ALTER TABLE public.document_chunks DROP COLUMN IF EXISTS content_tsv;",
    """
    ALTER TABLE public.document_chunks
        ADD COLUMN content_tsv tsvector GENERATED ALWAYS AS (
            to_tsvector('simple', coalesce(section_path, '') || ' ' || content)
        ) STORED;
    """,
    "CREATE INDEX idx_document_chunks_tsv ON public.document_chunks USING gin (content_tsv);",
    "ALTER TABLE public.document_chunks ALTER COLUMN embedding TYPE vector(1024) USING embedding::vector(1024);",
    "CREATE INDEX idx_document_chunks_embedding_hnsw ON public.document_chunks USING hnsw (embedding vector_cosine_ops);",
    "DELETE FROM public.embedding_spaces WHERE id IN ('01930000-0000-7000-8000-000000000902'::uuid, '01930000-0000-7000-8000-000000000903'::uuid);",
    "ALTER TABLE public.embedding_spaces DROP CONSTRAINT IF EXISTS uq_embedding_spaces_id_dim;",
)


def upgrade() -> None:
    _exec_all(UPGRADE_STATEMENTS)


def downgrade() -> None:
    _exec_all(DOWNGRADE_STATEMENTS)
