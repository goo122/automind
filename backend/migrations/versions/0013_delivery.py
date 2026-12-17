"""Project-scoped delivery ledger for completed auctions."""

from alembic import op

revision = "0013_delivery"
down_revision = "0012_vehicle_disposition"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.delivery_records (
            deal_id uuid PRIMARY KEY REFERENCES public.analytics_auction_deals(id),
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            owner_id uuid NOT NULL REFERENCES public.users(id),
            owner_name text NOT NULL,
            due_date date NOT NULL,
            paid numeric(12,2) NOT NULL CHECK (paid >= 0),
            payment_ref text NOT NULL,
            materials jsonb NOT NULL,
            missing_count integer NOT NULL CHECK (missing_count >= 0),
            finished_at timestamptz,
            revision integer NOT NULL,
            FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects(tenant_id, id)
        )
    """)
    op.execute("ALTER TABLE public.delivery_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.delivery_records FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.delivery_records TO automind_api")
    op.execute("""
        CREATE POLICY delivery_project ON public.delivery_records TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.delivery_records")
