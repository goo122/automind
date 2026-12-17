"""Keep assignment deadlines and completed cycles across repeated alerts."""
from alembic import op

revision = "0026_lifecycle"
down_revision = "0025_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.agent_assignments
        ADD COLUMN started timestamptz, ADD COLUMN deadline timestamptz,
        ADD COLUMN priority int, ADD COLUMN level int NOT NULL DEFAULT 0,
        ADD COLUMN position text, ADD COLUMN label text
    """)
    op.execute("""
        CREATE TABLE public.agent_completions (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, task_key text NOT NULL,
            revision int NOT NULL, label text NOT NULL, position text NOT NULL,
            assignee uuid NOT NULL, started timestamptz NOT NULL,
            deadline timestamptz NOT NULL, finished timestamptz NOT NULL,
            rating int CHECK (rating BETWEEN 1 AND 5), reviewer uuid,
            PRIMARY KEY (tenant_id,project_id,task_key,revision),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE public.agent_completions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.agent_completions FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.agent_completions TO automind_api")
    op.execute("""
        CREATE POLICY completion_scope ON public.agent_completions TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id',true),'')::uuid AND
            project_id = NULLIF(current_setting('app.project_id',true),'')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.agent_completions")
    op.execute("""
        ALTER TABLE public.agent_assignments DROP COLUMN started, DROP COLUMN deadline,
        DROP COLUMN priority, DROP COLUMN level, DROP COLUMN position, DROP COLUMN label
    """)
