"""Scheduled inventory goals with confirmed aged-stock snapshots."""
from alembic import op

revision = "0029_goals"
down_revision = "0028_reflection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.inventory_counts ADD COLUMN aged integer CHECK(aged>=0)")
    op.execute("""
        CREATE TABLE public.inventory_goals (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            owner_id uuid NOT NULL REFERENCES public.users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            next_run timestamptz, data jsonb NOT NULL,
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX one_active_goal ON public.inventory_goals(tenant_id,project_id)
        WHERE next_run IS NOT NULL
    """)
    op.execute("ALTER TABLE public.inventory_goals ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.inventory_goals FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.inventory_goals TO automind_api")
    op.execute("""
        CREATE POLICY scoped_access ON public.inventory_goals TO automind_api USING (
            tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid AND
            project_id=NULLIF(current_setting('app.project_id',true),'')::uuid
        )
    """)
    op.execute("GRANT SELECT ON public.inventory_goals TO automind_definer")
    op.execute("""
        CREATE POLICY due_read ON public.inventory_goals FOR SELECT
        TO automind_definer USING (true)
    """)
    op.execute("""
        CREATE FUNCTION public.due_inventory_goals()
        RETURNS TABLE(id uuid,tenant_id uuid,project_id uuid,owner_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT g.id,g.tenant_id,g.project_id,g.owner_id
            FROM public.inventory_goals g
            JOIN public.projects p ON p.tenant_id=g.tenant_id AND p.id=g.project_id
            JOIN public.tenants t ON t.id=g.tenant_id
            JOIN public.users u ON u.id=g.owner_id
            JOIN public.tenant_memberships tm ON tm.tenant_id=t.id AND tm.user_id=u.id
            JOIN public.project_memberships pm ON pm.tenant_id=t.id
                AND pm.project_id=p.id AND pm.user_id=u.id
            WHERE g.next_run<=now() AND tm.status='active' AND pm.status='active'
              AND pm.role='project_admin' AND t.status='active' AND p.status='active'
              AND u.status='active'
              AND NOT EXISTS (SELECT 1 FROM public.app_is_project_frozen(t.id,p.id) WHERE frozen)
        $$
    """)
    op.execute("ALTER FUNCTION public.due_inventory_goals() OWNER TO automind_definer")
    op.execute("REVOKE ALL ON FUNCTION public.due_inventory_goals() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.due_inventory_goals() TO automind_worker")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.due_inventory_goals()")
    op.execute("DROP TABLE public.inventory_goals")
    op.execute("ALTER TABLE public.inventory_counts DROP COLUMN aged")
