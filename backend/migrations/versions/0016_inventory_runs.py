"""Private checkpoints for inventory task execution."""

from alembic import op

revision = "0016_inventory_runs"
down_revision = "0015_knowledge_gaps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.inventory_runs (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            owner_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL,
            state jsonb NOT NULL,
            FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects(tenant_id, id)
                ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX inventory_runs_owner ON public.inventory_runs (owner_id, project_id, expires_at)")
    op.execute("ALTER TABLE public.inventory_runs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.inventory_runs FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.inventory_runs TO automind_api")
    op.execute("""
        CREATE POLICY inventory_run_owner ON public.inventory_runs TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
            AND owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.inventory_runs")
