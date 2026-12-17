"""Record project-scoped source coverage for vehicle disposition.

Revision ID: 0012_vehicle_disposition
Revises: 0011_sec_ocr_gw_approvals
"""

from alembic import op

revision = "0012_vehicle_disposition"
down_revision = "0011_sec_ocr_gw_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.vehicle_disposition_batches (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            batch_ref varchar(120) NOT NULL CHECK (length(btrim(batch_ref)) > 0),
            inventory_as_of date NOT NULL,
            deals_from date NOT NULL,
            deals_through date NOT NULL CHECK (deals_through >= deals_from),
            synced_at timestamptz NOT NULL,
            confirmed_at timestamptz NOT NULL DEFAULT now(),
            confirmed_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            PRIMARY KEY (tenant_id, project_id),
            FOREIGN KEY (tenant_id, project_id)
                REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
        )
    """)
    op.execute("ALTER TABLE public.vehicle_disposition_batches ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.vehicle_disposition_batches FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.vehicle_disposition_batches TO automind_api")
    op.execute("""
        CREATE POLICY p_vehicle_disposition_batch_scope ON public.vehicle_disposition_batches
        TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.vehicle_disposition_batches")
