"""Allow the schedule selector to check the project freeze state."""

from alembic import op

revision = "0022_report_freeze"
down_revision = "0021_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.app_is_project_frozen(uuid,uuid) TO automind_definer"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.app_is_project_frozen(uuid,uuid) FROM automind_definer"
    )

