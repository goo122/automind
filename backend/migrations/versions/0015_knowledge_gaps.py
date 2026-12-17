"""Project knowledge gaps with topic counters only, no conversation text."""

from alembic import op

revision = "0015_knowledge_gaps"
down_revision = "0014_claim_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.knowledge_gaps (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            kb_id uuid NOT NULL,
            topic text NOT NULL,
            hits bigint NOT NULL DEFAULT 1,
            handled bigint NOT NULL DEFAULT 0 CHECK (handled BETWEEN 0 AND hits),
            last_seen timestamptz NOT NULL DEFAULT now(),
            handled_at timestamptz,
            handled_by uuid REFERENCES public.users(id),
            PRIMARY KEY (kb_id, topic),
            FOREIGN KEY (tenant_id, project_id, kb_id)
                REFERENCES public.knowledge_bases(tenant_id, project_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE public.knowledge_gaps ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.knowledge_gaps FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.knowledge_gaps TO automind_api")
    op.execute("""
        CREATE POLICY gap_project ON public.knowledge_gaps TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.knowledge_gaps")
