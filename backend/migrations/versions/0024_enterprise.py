"""Scoped, append-only enterprise feed and CRM delivery receipts."""

from alembic import op

revision = "0024_enterprise"
down_revision = "0023_p0_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.enterprise_events (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, stream text NOT NULL,
            seq bigint NOT NULL CHECK(seq>0), external_id text NOT NULL,
            payload jsonb NOT NULL, actor uuid NOT NULL REFERENCES public.users(id),
            received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (tenant_id,project_id,stream,seq),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX enterprise_latest ON public.enterprise_events
            (tenant_id,project_id,stream,external_id,seq DESC)
    """)
    op.execute("""
        CREATE TABLE public.crm_outbox (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, id uuid NOT NULL,
            external_id text NOT NULL, expected bigint NOT NULL, target text NOT NULL,
            actor uuid NOT NULL REFERENCES public.users(id), attempts integer NOT NULL DEFAULT 1,
            state text NOT NULL DEFAULT 'pending', reason text NOT NULL DEFAULT '',
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (tenant_id,project_id,id),
            FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX crm_one_pending ON public.crm_outbox
          (tenant_id,project_id,external_id) WHERE state IN ('pending','failed')
    """)
    for table in ("enterprise_events", "crm_outbox"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT,INSERT ON public.{table} TO automind_api")
        op.execute(f"""
            CREATE POLICY project_only ON public.{table} TO automind_api USING (
                tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
                AND project_id=NULLIF(current_setting('app.project_id',true),'')::uuid
            )
        """)
    op.execute(
        "GRANT UPDATE(state,reason,attempts,updated_at) ON public.crm_outbox TO automind_api"
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.crm_outbox")
    op.execute("DROP TABLE public.enterprise_events")
