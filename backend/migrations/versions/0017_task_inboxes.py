"""Personal notification state, isolated by user and business line."""

from alembic import op

revision = "0017_task_inboxes"
down_revision = "0016_inventory_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.task_inboxes (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            items jsonb NOT NULL DEFAULT '{}',
            PRIMARY KEY (tenant_id, project_id, user_id),
            FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects(tenant_id, id)
                ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE public.task_inboxes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.task_inboxes FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.task_inboxes TO automind_api")
    op.execute("""
        CREATE POLICY task_inbox_owner ON public.task_inboxes TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.task_inboxes")
