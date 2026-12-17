"""Confirmed inventory counts and personal decision outcomes."""

from alembic import op

revision = "0019_decisions"
down_revision = "0018_work_order_close"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.inventory_counts (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, day date NOT NULL,
            batch_ref text NOT NULL, synced_at timestamptz NOT NULL, units integer NOT NULL,
            PRIMARY KEY (tenant_id,project_id,day,batch_ref),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.decision_log (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            metric text NOT NULL, baseline_day date NOT NULL, accepted boolean NOT NULL,
            note text NOT NULL, suggestion text NOT NULL, baseline numeric, followup numeric,
            decided_at timestamptz NOT NULL DEFAULT now(), reviewed_at timestamptz,
            PRIMARY KEY (tenant_id,project_id,user_id,metric,baseline_day),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
                ON DELETE CASCADE
        )
    """)
    for table in ("inventory_counts", "decision_log"):
        owner = (
            "AND user_id=NULLIF(current_setting('app.user_id',true),'')::uuid"
            if table == "decision_log"
            else ""
        )
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT,INSERT,UPDATE ON public.{table} TO automind_api")
        op.execute(f"""
            CREATE POLICY scoped_access ON public.{table} TO automind_api USING (
                tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
                AND project_id=NULLIF(current_setting('app.project_id',true),'')::uuid {owner}
            )
        """)


def downgrade() -> None:
    op.execute("DROP TABLE public.decision_log")
    op.execute("DROP TABLE public.inventory_counts")
