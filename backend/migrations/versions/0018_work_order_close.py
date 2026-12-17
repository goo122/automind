"""Record actual work order closures for the dashboard, leaving legacy gaps null."""

from alembic import op

revision = "0018_work_order_close"
down_revision = "0017_task_inboxes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.after_sales_work_orders ADD COLUMN closed_at timestamptz")
    op.execute("""
        CREATE FUNCTION public.record_work_order_close() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status <> 'closed' THEN
                NEW.closed_at := NULL;
            ELSIF TG_OP = 'INSERT' OR OLD.status <> 'closed' THEN
                NEW.closed_at := COALESCE(NEW.closed_at, statement_timestamp());
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER work_order_close BEFORE INSERT OR UPDATE OF status
        ON public.after_sales_work_orders FOR EACH ROW EXECUTE FUNCTION public.record_work_order_close()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER work_order_close ON public.after_sales_work_orders")
    op.execute("DROP FUNCTION public.record_work_order_close()")
    op.execute("ALTER TABLE public.after_sales_work_orders DROP COLUMN closed_at")
