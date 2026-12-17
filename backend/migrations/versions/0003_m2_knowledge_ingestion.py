"""M2 knowledge bases, documents, versions, builds, chunks, jobs, purge tasks, and RLS.

Revision ID: 0003_m2_knowledge_ingestion
Revises: 0002_m1_identity_access_rls
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_m2_knowledge_ingestion"
down_revision: str | Sequence[str] | None = "0002_m1_identity_access_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _exec_all(statements: Sequence[str]) -> None:
    """Execute SQL statements individually (required by asyncpg prepared statements)."""
    for stmt in statements:
        op.execute(stmt)


UPGRADE_STATEMENTS: tuple[str, ...] = (
    # 1. Embedding spaces registry
    """
    CREATE TABLE public.embedding_spaces (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        model_name varchar(128) NOT NULL,
        dimension integer NOT NULL CHECK (dimension > 0),
        metric varchar(24) NOT NULL DEFAULT 'cosine' CHECK (metric IN ('cosine')),
        status varchar(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'deprecated')),
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (model_name, dimension, metric)
    );
    """,
    """
    INSERT INTO public.embedding_spaces (id, model_name, dimension, metric, status)
    VALUES (
        '01930000-0000-7000-8000-000000000901'::uuid,
        'fake-model-v1',
        1024,
        'cosine',
        'active'
    )
    ON CONFLICT (id) DO NOTHING;
    """,
    # 2. Knowledge bases
    """
    CREATE TABLE public.knowledge_bases (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        name varchar(120) NOT NULL,
        description text NOT NULL DEFAULT '',
        status varchar(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
        active_generation_id uuid NULL,
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, id),
        UNIQUE (tenant_id, project_id, name),
        CONSTRAINT fk_kb_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    # 3. Index generations
    """
    CREATE TABLE public.index_generations (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        generation_no integer NOT NULL CHECK (generation_no >= 1),
        embedding_space_id uuid NOT NULL REFERENCES public.embedding_spaces(id) ON DELETE RESTRICT,
        chunking_profile varchar(64) NOT NULL DEFAULT 'automotive_v1',
        status varchar(24) NOT NULL DEFAULT 'active'
            CHECK (status IN ('building', 'active', 'retired', 'failed')),
        created_at timestamptz NOT NULL DEFAULT now(),
        activated_at timestamptz NULL,
        UNIQUE (tenant_id, project_id, kb_id, id),
        UNIQUE (tenant_id, project_id, kb_id, generation_no),
        CONSTRAINT fk_gen_kb FOREIGN KEY (tenant_id, project_id, kb_id)
            REFERENCES public.knowledge_bases(tenant_id, project_id, id) ON DELETE RESTRICT
    );
    """,
    """
    ALTER TABLE public.knowledge_bases
        ADD CONSTRAINT fk_kb_active_generation
        FOREIGN KEY (tenant_id, project_id, id, active_generation_id)
        REFERENCES public.index_generations(tenant_id, project_id, kb_id, id)
        DEFERRABLE INITIALLY DEFERRED;
    """,
    # 4. Documents
    """
    CREATE TABLE public.documents (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        title varchar(255) NOT NULL,
        status varchar(24) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'withdrawn', 'purging', 'purged')),
        desired_version_id uuid NULL,
        published_version_id uuid NULL,
        latest_version_no integer NOT NULL DEFAULT 0 CHECK (latest_version_no >= 0),
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        withdrawn_by uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
        withdrawn_at timestamptz NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, kb_id, id),
        CONSTRAINT fk_doc_kb FOREIGN KEY (tenant_id, project_id, kb_id)
            REFERENCES public.knowledge_bases(tenant_id, project_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_documents_kb_status ON public.documents (tenant_id, project_id, kb_id, status, created_at DESC, id DESC);",
    # 5. Document versions (with immutable per-version metadata snapshot)
    """
    CREATE TABLE public.document_versions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        document_id uuid NOT NULL,
        version_no integer NOT NULL CHECK (version_no >= 1),
        filename varchar(255) NOT NULL,
        mime_type varchar(128) NOT NULL,
        size_bytes bigint NOT NULL CHECK (size_bytes > 0),
        checksum_sha256 varchar(64) NOT NULL,
        storage_key text NOT NULL,
        storage_version_id text NOT NULL,
        display_name varchar(255) NOT NULL,
        category varchar(64) NOT NULL DEFAULT 'general',
        tags text[] NOT NULL DEFAULT ARRAY[]::text[],
        effective_from timestamptz NULL,
        effective_to timestamptz NULL,
        status varchar(24) NOT NULL DEFAULT 'uploaded'
            CHECK (status IN ('uploaded', 'processing', 'published', 'failed', 'superseded', 'withdrawn', 'purged')),
        scan_status varchar(24) NOT NULL DEFAULT 'pending'
            CHECK (scan_status IN ('pending', 'clean', 'infected', 'skipped_dev')),
        published_at timestamptz NULL,
        superseded_at timestamptz NULL,
        history_expires_at timestamptz NULL,
        created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_doc_ver_effective_range CHECK (
            effective_from IS NULL OR effective_to IS NULL OR effective_from <= effective_to
        ),
        UNIQUE (tenant_id, project_id, kb_id, document_id, id),
        UNIQUE (tenant_id, project_id, document_id, version_no),
        CONSTRAINT fk_doc_ver_doc FOREIGN KEY (tenant_id, project_id, kb_id, document_id)
            REFERENCES public.documents(tenant_id, project_id, kb_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_document_versions_tags ON public.document_versions USING gin (tags);",
    "CREATE INDEX idx_document_versions_doc_status ON public.document_versions (tenant_id, project_id, kb_id, document_id, status);",
    """
    ALTER TABLE public.documents
        ADD CONSTRAINT fk_doc_desired_version
        FOREIGN KEY (tenant_id, project_id, kb_id, id, desired_version_id)
        REFERENCES public.document_versions(tenant_id, project_id, kb_id, document_id, id)
        DEFERRABLE INITIALLY DEFERRED;
    """,
    """
    ALTER TABLE public.documents
        ADD CONSTRAINT fk_doc_published_version
        FOREIGN KEY (tenant_id, project_id, kb_id, id, published_version_id)
        REFERENCES public.document_versions(tenant_id, project_id, kb_id, document_id, id)
        DEFERRABLE INITIALLY DEFERRED;
    """,
    # 6. Document builds
    """
    CREATE TABLE public.document_builds (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        document_id uuid NOT NULL,
        version_id uuid NOT NULL,
        generation_id uuid NOT NULL,
        build_no integer NOT NULL DEFAULT 1 CHECK (build_no >= 1),
        status varchar(24) NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'running', 'ready', 'published', 'failed', 'cancelled', 'withdrawn', 'purged')),
        chunk_count integer NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
        error_code varchar(64) NULL,
        error_message text NULL,
        started_at timestamptz NULL,
        finished_at timestamptz NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, kb_id, document_id, version_id, generation_id, id),
        UNIQUE (tenant_id, project_id, version_id, generation_id, build_no),
        CONSTRAINT fk_build_version FOREIGN KEY (tenant_id, project_id, kb_id, document_id, version_id)
            REFERENCES public.document_versions(tenant_id, project_id, kb_id, document_id, id) ON DELETE RESTRICT,
        CONSTRAINT fk_build_generation FOREIGN KEY (tenant_id, project_id, kb_id, generation_id)
            REFERENCES public.index_generations(tenant_id, project_id, kb_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_document_builds_doc_ver ON public.document_builds (tenant_id, project_id, document_id, version_id, created_at DESC);",
    # 7. Document chunks
    """
    CREATE TABLE public.document_chunks (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        document_id uuid NOT NULL,
        version_id uuid NOT NULL,
        generation_id uuid NOT NULL,
        build_id uuid NOT NULL,
        chunk_index integer NOT NULL CHECK (chunk_index >= 0),
        page_start integer NULL,
        page_end integer NULL,
        section_path text NOT NULL DEFAULT '',
        content text NOT NULL,
        token_count integer NOT NULL CHECK (token_count >= 0),
        content_tsv tsvector GENERATED ALWAYS AS (
            to_tsvector('simple', coalesce(section_path, '') || ' ' || content)
        ) STORED,
        embedding vector(1024) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, build_id, chunk_index),
        CONSTRAINT fk_chunk_build FOREIGN KEY (
            tenant_id, project_id, kb_id, document_id, version_id, generation_id, build_id
        ) REFERENCES public.document_builds(
            tenant_id, project_id, kb_id, document_id, version_id, generation_id, id
        ) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX idx_document_chunks_tsv ON public.document_chunks USING gin (content_tsv);",
    "CREATE INDEX idx_document_chunks_embedding_hnsw ON public.document_chunks USING hnsw (embedding vector_cosine_ops);",
    "CREATE INDEX idx_document_chunks_scope_gen_ver ON public.document_chunks (tenant_id, project_id, kb_id, generation_id, version_id);",
    "CREATE INDEX idx_document_chunks_doc_ver_idx ON public.document_chunks (tenant_id, project_id, document_id, version_id, chunk_index);",
    # 8. Document processing jobs
    """
    CREATE TABLE public.document_processing_jobs (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        kb_id uuid NOT NULL,
        document_id uuid NOT NULL,
        version_id uuid NOT NULL,
        generation_id uuid NOT NULL,
        build_id uuid NOT NULL,
        job_type varchar(32) NOT NULL DEFAULT 'ingest_version'
            CHECK (job_type IN ('ingest_version', 'rebuild_generation')),
        status varchar(24) NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'dead_letter', 'cancelled')),
        attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
        max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
        lease_owner text NULL,
        lease_epoch integer NOT NULL DEFAULT 0 CHECK (lease_epoch >= 0),
        lease_until timestamptz NULL,
        error_code varchar(64) NULL,
        error_message text NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        finished_at timestamptz NULL,
        CONSTRAINT fk_job_build FOREIGN KEY (
            tenant_id, project_id, kb_id, document_id, version_id, generation_id, build_id
        ) REFERENCES public.document_builds(
            tenant_id, project_id, kb_id, document_id, version_id, generation_id, id
        ) ON DELETE RESTRICT
    );
    """,
    """
    CREATE UNIQUE INDEX uq_jobs_active_build
        ON public.document_processing_jobs (build_id)
        WHERE status IN ('queued', 'running');
    """,
    """
    CREATE INDEX idx_jobs_claim
        ON public.document_processing_jobs (status, lease_until, created_at)
        WHERE status IN ('queued', 'running');
    """,
    "CREATE INDEX idx_jobs_doc_ver ON public.document_processing_jobs (tenant_id, project_id, document_id, version_id, created_at DESC);",
    # 9. Purge tasks
    """
    CREATE TABLE public.purge_tasks (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        document_id uuid NOT NULL,
        version_id uuid NULL,
        storage_key text NOT NULL,
        storage_version_id text NOT NULL,
        status varchar(24) NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'running', 'completed', 'failed')),
        attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
        lease_owner text NULL,
        lease_until timestamptz NULL,
        last_error text NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        completed_at timestamptz NULL,
        UNIQUE (storage_key, storage_version_id),
        CONSTRAINT fk_purge_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE INDEX idx_purge_tasks_claim
        ON public.purge_tasks (status, lease_until, created_at)
        WHERE status IN ('pending', 'running', 'failed');
    """,
    # 10. Role grants
    "GRANT SELECT ON public.embedding_spaces TO automind_api, automind_worker;",
    "GRANT SELECT ON public.document_chunks TO automind_api;",
    """
    GRANT SELECT, INSERT, UPDATE ON
        public.knowledge_bases,
        public.index_generations,
        public.documents,
        public.document_versions,
        public.document_builds,
        public.document_processing_jobs,
        public.purge_tasks
        TO automind_api;
    """,
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.knowledge_bases,
        public.index_generations,
        public.documents,
        public.document_versions,
        public.document_builds,
        public.document_chunks,
        public.document_processing_jobs,
        public.purge_tasks
        TO automind_worker;
    """,
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.embedding_spaces,
        public.knowledge_bases,
        public.index_generations,
        public.documents,
        public.document_versions,
        public.document_builds,
        public.document_chunks,
        public.document_processing_jobs,
        public.purge_tasks
        TO automind_definer;
    """,
    # 11. Enable & FORCE RLS on all 9 M2 tables
    "ALTER TABLE public.embedding_spaces ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.embedding_spaces FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.knowledge_bases ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.knowledge_bases FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.index_generations ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.index_generations FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.documents ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.documents FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_versions ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_versions FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_builds ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_builds FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_chunks ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_chunks FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_processing_jobs ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.document_processing_jobs FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.purge_tasks ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.purge_tasks FORCE ROW LEVEL SECURITY;",
    # Definer policies under FORCE RLS
    "CREATE POLICY p_definer_embedding_spaces ON public.embedding_spaces FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_knowledge_bases ON public.knowledge_bases FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_index_generations ON public.index_generations FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_documents ON public.documents FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_document_versions ON public.document_versions FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_document_builds ON public.document_builds FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_document_chunks ON public.document_chunks FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_jobs ON public.document_processing_jobs FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_purge_tasks ON public.purge_tasks FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    # API & Worker policies on embedding_spaces
    "CREATE POLICY p_api_embedding_spaces_read ON public.embedding_spaces FOR SELECT TO automind_api USING (true);",
    "CREATE POLICY p_worker_embedding_spaces_read ON public.embedding_spaces FOR SELECT TO automind_worker USING (true);",
    # API & Worker tenant+project isolation policies on the 8 scoped tables
    """
    CREATE POLICY p_api_kb_scope ON public.knowledge_bases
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
    CREATE POLICY p_worker_kb_scope ON public.knowledge_bases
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
    CREATE POLICY p_api_gen_scope ON public.index_generations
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
    CREATE POLICY p_worker_gen_scope ON public.index_generations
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
    CREATE POLICY p_api_documents_scope ON public.documents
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
    CREATE POLICY p_worker_documents_scope ON public.documents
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
    CREATE POLICY p_api_doc_versions_scope ON public.document_versions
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
    CREATE POLICY p_worker_doc_versions_scope ON public.document_versions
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
    CREATE POLICY p_api_doc_builds_scope ON public.document_builds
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
    CREATE POLICY p_worker_doc_builds_scope ON public.document_builds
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
    CREATE POLICY p_api_doc_chunks_scope ON public.document_chunks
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
    CREATE POLICY p_worker_doc_chunks_scope ON public.document_chunks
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
    CREATE POLICY p_api_jobs_scope ON public.document_processing_jobs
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
    CREATE POLICY p_worker_jobs_scope ON public.document_processing_jobs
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
    CREATE POLICY p_api_purge_tasks_scope ON public.purge_tasks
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
    CREATE POLICY p_worker_purge_tasks_scope ON public.purge_tasks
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
    # Allow automind_worker to append scoped audit events
    """
    CREATE POLICY p_worker_audit_insert ON public.audit_events
        FOR INSERT TO automind_worker
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    # 12. Worker-only SECURITY DEFINER queue/lease/purge functions
    """
    CREATE FUNCTION public.app_claim_next_job(
        p_worker_id text,
        p_lease_seconds integer DEFAULT 60
    )
    RETURNS TABLE (
        job_id uuid,
        tenant_id uuid,
        project_id uuid,
        kb_id uuid,
        document_id uuid,
        version_id uuid,
        generation_id uuid,
        build_id uuid,
        job_type varchar,
        attempt integer,
        max_attempts integer,
        lease_epoch integer,
        storage_key text,
        storage_version_id text,
        filename varchar,
        mime_type varchar,
        size_bytes bigint,
        checksum_sha256 varchar,
        chunking_profile varchar,
        model_name varchar,
        dimension integer
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_job public.document_processing_jobs%ROWTYPE;
    BEGIN
        -- Cancel queued/running jobs whose documents were withdrawn
        WITH withdrawn_jobs AS (
            UPDATE public.document_processing_jobs AS j
            SET status = 'cancelled',
                finished_at = COALESCE(j.finished_at, now()),
                updated_at = now()
            FROM public.documents AS d
            WHERE d.id = j.document_id
              AND d.tenant_id = j.tenant_id
              AND d.project_id = j.project_id
              AND d.status <> 'active'
              AND j.status IN ('queued', 'running')
            RETURNING j.build_id
        )
        UPDATE public.document_builds AS b
        SET status = 'cancelled',
            finished_at = COALESCE(b.finished_at, now())
        FROM withdrawn_jobs AS w
        WHERE b.id = w.build_id
          AND b.status IN ('queued', 'running');

        -- Move expired running jobs that exhausted attempts to dead_letter
        WITH exhausted AS (
            UPDATE public.document_processing_jobs AS j
            SET status = 'dead_letter',
                error_code = COALESCE(j.error_code, 'WORKER_LEASE_EXHAUSTED'),
                error_message = COALESCE(j.error_message, 'Worker lease expired after max attempts'),
                finished_at = COALESCE(j.finished_at, now()),
                updated_at = now()
            WHERE j.status = 'running'
              AND j.lease_until < now()
              AND j.attempt >= j.max_attempts
            RETURNING j.build_id, j.version_id
        ),
        failed_builds AS (
            UPDATE public.document_builds AS b
            SET status = 'failed',
                error_code = COALESCE(b.error_code, 'WORKER_LEASE_EXHAUSTED'),
                error_message = COALESCE(b.error_message, 'Worker lease expired after max attempts'),
                finished_at = COALESCE(b.finished_at, now())
            FROM exhausted AS e
            WHERE b.id = e.build_id
              AND b.status IN ('queued', 'running')
        )
        UPDATE public.document_versions AS dv
        SET status = 'failed'
        FROM exhausted AS e
        WHERE dv.id = e.version_id
          AND dv.status IN ('uploaded', 'processing');

        -- Atomically claim next queued or reclaimable expired running job
        SELECT j.*
        INTO v_job
        FROM public.document_processing_jobs AS j
        JOIN public.documents AS d
          ON d.id = j.document_id
         AND d.tenant_id = j.tenant_id
         AND d.project_id = j.project_id
        WHERE d.status = 'active'
          AND (
              j.status = 'queued'
              OR (j.status = 'running' AND j.lease_until < now() AND j.attempt < j.max_attempts)
          )
        ORDER BY j.created_at ASC, j.id ASC
        FOR UPDATE OF j SKIP LOCKED
        LIMIT 1;

        IF NOT FOUND THEN
            RETURN;
        END IF;

        UPDATE public.document_processing_jobs AS j
        SET status = 'running',
            attempt = j.attempt + 1,
            lease_owner = p_worker_id,
            lease_epoch = j.lease_epoch + 1,
            lease_until = now() + make_interval(secs => p_lease_seconds),
            updated_at = now()
        WHERE j.id = v_job.id
        RETURNING j.* INTO v_job;

        UPDATE public.document_builds AS b
        SET status = 'running',
            started_at = COALESCE(b.started_at, now())
        WHERE b.id = v_job.build_id
          AND b.status IN ('queued', 'running');

        UPDATE public.document_versions AS dv
        SET status = 'processing'
        WHERE dv.id = v_job.version_id
          AND dv.status IN ('uploaded', 'failed');

        RETURN QUERY
        SELECT
            v_job.id,
            v_job.tenant_id,
            v_job.project_id,
            v_job.kb_id,
            v_job.document_id,
            v_job.version_id,
            v_job.generation_id,
            v_job.build_id,
            v_job.job_type,
            v_job.attempt,
            v_job.max_attempts,
            v_job.lease_epoch,
            dv.storage_key,
            dv.storage_version_id,
            dv.filename,
            dv.mime_type,
            dv.size_bytes,
            dv.checksum_sha256,
            ig.chunking_profile,
            es.model_name,
            es.dimension
        FROM public.document_versions AS dv
        JOIN public.index_generations AS ig
          ON ig.id = v_job.generation_id
         AND ig.tenant_id = v_job.tenant_id
         AND ig.project_id = v_job.project_id
        JOIN public.embedding_spaces AS es
          ON es.id = ig.embedding_space_id
        WHERE dv.id = v_job.version_id
          AND dv.tenant_id = v_job.tenant_id
          AND dv.project_id = v_job.project_id;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_claim_next_job(text, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_claim_next_job(text, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_claim_next_job(text, integer) TO automind_worker;",
    """
    CREATE FUNCTION public.app_renew_job_lease(
        p_job_id uuid,
        p_lease_epoch integer,
        p_worker_id text,
        p_lease_seconds integer DEFAULT 60
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        UPDATE public.document_processing_jobs AS j
        SET lease_until = now() + make_interval(secs => p_lease_seconds),
            updated_at = now()
        WHERE j.id = p_job_id
          AND j.status = 'running'
          AND j.lease_epoch = p_lease_epoch
          AND j.lease_owner = p_worker_id;

        RETURN FOUND;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_renew_job_lease(uuid, integer, text, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_renew_job_lease(uuid, integer, text, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_renew_job_lease(uuid, integer, text, integer) TO automind_worker;",
    """
    CREATE FUNCTION public.app_claim_next_purge_task(
        p_worker_id text,
        p_lease_seconds integer DEFAULT 60
    )
    RETURNS TABLE (
        task_id uuid,
        tenant_id uuid,
        project_id uuid,
        document_id uuid,
        version_id uuid,
        storage_key text,
        storage_version_id text,
        attempt integer
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_task public.purge_tasks%ROWTYPE;
    BEGIN
        SELECT pt.*
        INTO v_task
        FROM public.purge_tasks AS pt
        WHERE pt.status = 'pending'
           OR (pt.status = 'failed' AND pt.updated_at <= now() - interval '2 seconds')
           OR (pt.status = 'running' AND pt.lease_until < now())
        ORDER BY pt.created_at ASC, pt.id ASC
        FOR UPDATE OF pt SKIP LOCKED
        LIMIT 1;

        IF NOT FOUND THEN
            RETURN;
        END IF;

        UPDATE public.purge_tasks AS pt
        SET status = 'running',
            attempt = pt.attempt + 1,
            lease_owner = p_worker_id,
            lease_until = now() + make_interval(secs => p_lease_seconds),
            updated_at = now()
        WHERE pt.id = v_task.id
        RETURNING pt.* INTO v_task;

        RETURN QUERY
        SELECT
            v_task.id,
            v_task.tenant_id,
            v_task.project_id,
            v_task.document_id,
            v_task.version_id,
            v_task.storage_key,
            v_task.storage_version_id,
            v_task.attempt;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_claim_next_purge_task(text, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_claim_next_purge_task(text, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_claim_next_purge_task(text, integer) TO automind_worker;",
    """
    CREATE FUNCTION public.app_complete_purge_task(
        p_task_id uuid,
        p_succeeded boolean,
        p_error text DEFAULT NULL
    )
    RETURNS void
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        IF p_succeeded THEN
            UPDATE public.purge_tasks
            SET status = 'completed',
                completed_at = now(),
                updated_at = now(),
                last_error = NULL
            WHERE id = p_task_id;
        ELSE
            UPDATE public.purge_tasks
            SET status = 'failed',
                updated_at = now(),
                last_error = p_error
            WHERE id = p_task_id;
        END IF;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_complete_purge_task(uuid, boolean, text) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_complete_purge_task(uuid, boolean, text) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_complete_purge_task(uuid, boolean, text) TO automind_worker;",
)


DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP FUNCTION IF EXISTS public.app_complete_purge_task(uuid, boolean, text);",
    "DROP FUNCTION IF EXISTS public.app_claim_next_purge_task(text, integer);",
    "DROP FUNCTION IF EXISTS public.app_renew_job_lease(uuid, integer, text, integer);",
    "DROP FUNCTION IF EXISTS public.app_claim_next_job(text, integer);",
    "DROP POLICY IF EXISTS p_worker_audit_insert ON public.audit_events;",
    "DROP TABLE IF EXISTS public.purge_tasks CASCADE;",
    "DROP TABLE IF EXISTS public.document_processing_jobs CASCADE;",
    "DROP TABLE IF EXISTS public.document_chunks CASCADE;",
    "DROP TABLE IF EXISTS public.document_builds CASCADE;",
    "ALTER TABLE public.documents DROP CONSTRAINT IF EXISTS fk_doc_published_version;",
    "ALTER TABLE public.documents DROP CONSTRAINT IF EXISTS fk_doc_desired_version;",
    "DROP TABLE IF EXISTS public.document_versions CASCADE;",
    "DROP TABLE IF EXISTS public.documents CASCADE;",
    "ALTER TABLE public.knowledge_bases DROP CONSTRAINT IF EXISTS fk_kb_active_generation;",
    "DROP TABLE IF EXISTS public.index_generations CASCADE;",
    "DROP TABLE IF EXISTS public.knowledge_bases CASCADE;",
    "DROP TABLE IF EXISTS public.embedding_spaces CASCADE;",
)


def upgrade() -> None:
    _exec_all(UPGRADE_STATEMENTS)


def downgrade() -> None:
    _exec_all(DOWNGRADE_STATEMENTS)
