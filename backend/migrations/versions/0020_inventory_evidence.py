"""Preserve vehicle evidence for future inventory snapshots."""

from alembic import op

revision = "0020_inventory_evidence"
down_revision = "0019_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.inventory_counts ADD COLUMN vehicles jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE public.inventory_counts DROP COLUMN vehicles")
