"""Versioned business reports and opt-in project schedules."""

from alembic import op

revision = "0021_reports"
down_revision = "0020_inventory_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.business_reports (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, id uuid PRIMARY KEY,
            kind text NOT NULL, period_end date NOT NULL, version integer NOT NULL,
            author uuid NOT NULL, generated_at timestamptz NOT NULL DEFAULT now(),
            scheduled boolean NOT NULL, content jsonb NOT NULL,
            reviewer uuid, reviewed_at timestamptz, publisher uuid, published_at timestamptz,
            UNIQUE (tenant_id,project_id,kind,period_end,version),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.report_schedules (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, kind text NOT NULL,
            owner_id uuid NOT NULL, next_run date,
            PRIMARY KEY (tenant_id,project_id,kind),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE CASCADE
        )
    """)
    for table in ("business_reports", "report_schedules"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT,INSERT ON public.{table} TO automind_api")
        op.execute(f"""
            CREATE POLICY scoped_access ON public.{table} TO automind_api USING (
                tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
                AND project_id=NULLIF(current_setting('app.project_id',true),'')::uuid
            )
        """)
    op.execute(
        "GRANT UPDATE(reviewer,reviewed_at,publisher,published_at) ON public.business_reports TO automind_api"
    )
    op.execute("GRANT UPDATE ON public.report_schedules TO automind_api")
    op.execute("GRANT SELECT ON public.report_schedules TO automind_definer")
    op.execute(
        "CREATE POLICY due_read ON public.report_schedules FOR SELECT TO automind_definer USING (true)"
    )
    op.execute("""
        CREATE FUNCTION public.due_business_reports()
        RETURNS TABLE(tenant_id uuid,project_id uuid,owner_id uuid,kind text,next_run date)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT s.tenant_id,s.project_id,s.owner_id,s.kind,s.next_run
            FROM public.report_schedules s
            JOIN public.projects p ON p.tenant_id=s.tenant_id AND p.id=s.project_id
            JOIN public.tenants t ON t.id=s.tenant_id
            JOIN public.users u ON u.id=s.owner_id
            JOIN public.tenant_memberships tm ON tm.tenant_id=t.id AND tm.user_id=u.id
            JOIN public.project_memberships pm ON pm.tenant_id=t.id AND pm.project_id=p.id AND pm.user_id=u.id
            WHERE s.next_run <= (now() AT TIME ZONE 'Asia/Shanghai')::date
              AND tm.status='active' AND pm.status='active' AND pm.role='project_admin'
              AND t.status='active' AND p.status='active' AND u.status='active'
              AND NOT EXISTS (SELECT 1 FROM public.app_is_project_frozen(t.id,p.id) WHERE frozen)
        $$
    """)
    op.execute("ALTER FUNCTION public.due_business_reports() OWNER TO automind_definer")
    op.execute("REVOKE ALL ON FUNCTION public.due_business_reports() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.due_business_reports() TO automind_api")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.due_business_reports()")
    op.execute("DROP TABLE public.report_schedules")
    op.execute("DROP TABLE public.business_reports")
