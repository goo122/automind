"""Append-only warranty decisions in the current project."""

from alembic import op

revision = "0014_claim_reviews"
down_revision = "0013_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.claim_reviews (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            claim_id uuid NOT NULL REFERENCES public.analytics_warranty_claims(id),
            revision integer NOT NULL CHECK (revision > 0),
            actor_id uuid NOT NULL REFERENCES public.users(id),
            actor_name text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            request_id text NOT NULL,
            submission_key text NOT NULL,
            from_stage text NOT NULL,
            to_stage text NOT NULL,
            payload jsonb NOT NULL,
            source jsonb,
            PRIMARY KEY (claim_id, revision),
            UNIQUE (claim_id, submission_key),
            FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects(tenant_id, id)
        )
    """)
    op.execute("ALTER TABLE public.claim_reviews ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.claim_reviews FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT ON public.claim_reviews TO automind_api")
    op.execute("""
        CREATE POLICY claim_review_project ON public.claim_reviews TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.claim_reviews")
