"""One active goal per metric, including legacy inventory goals."""

from alembic import op

revision = "0030_goal_metrics"
down_revision = "0029_goals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX public.one_active_goal")
    op.execute("""
        CREATE UNIQUE INDEX one_active_goal ON public.inventory_goals
        (tenant_id,project_id,(coalesce(data->>'metric','inventory')))
        WHERE next_run IS NOT NULL
    """)


def downgrade() -> None:
    # Older workers interpret all active metrics as inventory.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.inventory_goals
                       WHERE next_run IS NOT NULL AND data->>'metric'<>'inventory') THEN
                RAISE EXCEPTION 'Stop non-inventory goals before downgrade';
            END IF;
        END $$
    """)
    op.execute("DROP INDEX public.one_active_goal")
    op.execute("""
        CREATE UNIQUE INDEX one_active_goal ON public.inventory_goals(tenant_id,project_id)
        WHERE next_run IS NOT NULL
    """)
