"""Attach reviewed handling methods to existing project-isolated completion cycles."""

from alembic import op

revision = "0027_experience"
down_revision = "0026_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.agent_completions ADD COLUMN method text")
    op.execute("""
        CREATE INDEX agent_completions_recent ON public.agent_completions
        (tenant_id, project_id, finished DESC)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX public.agent_completions_recent")
    op.execute("ALTER TABLE public.agent_completions DROP COLUMN method")
