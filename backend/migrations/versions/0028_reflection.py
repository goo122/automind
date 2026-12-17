"""Short-lived decision signals only. No VIN, user text or vehicle data."""

from alembic import op

revision = "0028_reflection"
down_revision = "0027_experience"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.agent_read_feedback (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            intent text NOT NULL, profile text NOT NULL,
            streak integer NOT NULL CHECK(streak BETWEEN 0 AND 2),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id,project_id,user_id,intent),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE public.agent_read_feedback ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.agent_read_feedback FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.agent_read_feedback TO automind_api")
    op.execute("""
        CREATE POLICY feedback_scope ON public.agent_read_feedback TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id',true),'')::uuid AND
            project_id = NULLIF(current_setting('app.project_id',true),'')::uuid AND
            user_id = NULLIF(current_setting('app.user_id',true),'')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.agent_read_feedback")
