"""Shared project assignment state for agent alerts."""
from alembic import op

revision = "0025_dispatch"
down_revision = "0024_enterprise"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.agent_assignments (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, task_key text NOT NULL,
            assignee uuid NOT NULL REFERENCES public.users(id),
            state text NOT NULL CHECK(state IN ('assigned','accepted','review','done')),
            revision int NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id,project_id,task_key),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE public.agent_assignments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.agent_assignments FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.agent_assignments TO automind_api")
    op.execute("""
        CREATE POLICY assignment_scope ON public.agent_assignments TO automind_api USING (
            tenant_id = NULLIF(current_setting('app.tenant_id',true),'')::uuid AND
            project_id = NULLIF(current_setting('app.project_id',true),'')::uuid
        )
    """)
    op.execute("""
        CREATE FUNCTION public.app_dispatch_members()
        RETURNS TABLE (uid uuid, name varchar, role varchar)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
          SELECT u.id,u.username,p.role FROM public.project_memberships p
          JOIN public.tenant_memberships t USING(tenant_id,user_id)
          JOIN public.users u ON u.id=p.user_id
          WHERE p.tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
            AND p.project_id=NULLIF(current_setting('app.project_id',true),'')::uuid
            AND t.status='active' AND p.status='active' AND u.status='active'
        $$
    """)
    op.execute("ALTER FUNCTION public.app_dispatch_members() OWNER TO automind_definer")
    op.execute("REVOKE ALL ON FUNCTION public.app_dispatch_members() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.app_dispatch_members() TO automind_api")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.app_dispatch_members()")
    op.execute("DROP TABLE public.agent_assignments")
