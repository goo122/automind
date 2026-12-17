"""Harden cross-tenant function grants, trigger search_path, composite FKs, and indexes."""

from alembic import op

revision = "0023_p0_security"
down_revision = "0022_report_freeze"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("REVOKE EXECUTE ON FUNCTION public.due_business_reports() FROM automind_api")
    op.execute("GRANT EXECUTE ON FUNCTION public.due_business_reports() TO automind_worker")

    op.execute("DROP TRIGGER IF EXISTS work_order_close ON public.after_sales_work_orders")
    op.execute("""
        CREATE OR REPLACE FUNCTION public.record_work_order_close()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF NEW.status <> 'closed' THEN
                NEW.closed_at := NULL;
            ELSIF TG_OP = 'INSERT' OR OLD.status <> 'closed' THEN
                NEW.closed_at := COALESCE(NEW.closed_at, statement_timestamp());
            ELSE
                NEW.closed_at := COALESCE(OLD.closed_at, NEW.closed_at, statement_timestamp());
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER work_order_close
        BEFORE INSERT OR UPDATE OF status, closed_at ON public.after_sales_work_orders
        FOR EACH ROW EXECUTE FUNCTION public.record_work_order_close()
    """)

    op.execute("""
        ALTER TABLE public.analytics_auction_deals
        ADD CONSTRAINT uq_aad_scope_id UNIQUE (tenant_id, project_id, id)
    """)
    op.execute("""
        ALTER TABLE public.delivery_records
        ADD CONSTRAINT fk_delivery_deal_scope
        FOREIGN KEY (tenant_id, project_id, deal_id)
        REFERENCES public.analytics_auction_deals(tenant_id, project_id, id)
    """)

    op.execute("""
        ALTER TABLE public.analytics_warranty_claims
        ADD CONSTRAINT uq_awc_scope_id UNIQUE (tenant_id, project_id, id)
    """)
    op.execute("""
        ALTER TABLE public.claim_reviews
        ADD CONSTRAINT fk_claim_review_claim_scope
        FOREIGN KEY (tenant_id, project_id, claim_id)
        REFERENCES public.analytics_warranty_claims(tenant_id, project_id, id)
    """)

    op.execute("""
        ALTER TABLE public.business_reports
        ADD CONSTRAINT fk_business_reports_author FOREIGN KEY (author) REFERENCES public.users(id),
        ADD CONSTRAINT fk_business_reports_reviewer FOREIGN KEY (reviewer) REFERENCES public.users(id),
        ADD CONSTRAINT fk_business_reports_publisher FOREIGN KEY (publisher) REFERENCES public.users(id),
        ADD CONSTRAINT chk_business_reports_version CHECK (version > 0)
    """)
    op.execute("""
        ALTER TABLE public.report_schedules
        ADD CONSTRAINT fk_report_schedules_owner FOREIGN KEY (owner_id) REFERENCES public.users(id)
    """)
    op.execute("""
        ALTER TABLE public.knowledge_gaps
        ADD CONSTRAINT chk_knowledge_gaps_hits CHECK (hits >= 1)
    """)
    op.execute("""
        ALTER TABLE public.inventory_counts
        ADD CONSTRAINT chk_inventory_counts_units CHECK (units >= 0)
    """)

    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_delivery_scope_open
        ON public.delivery_records (tenant_id, project_id, finished_at, due_date)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_gaps_scope_kb
        ON public.knowledge_gaps (tenant_id, project_id, kb_id)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_decision_log_user
        ON public.decision_log (tenant_id, project_id, user_id, decided_at DESC)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_business_reports_scope_gen
        ON public.business_reports (tenant_id, project_id, generated_at DESC, id)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS public.idx_business_reports_scope_gen")
    op.execute("DROP INDEX IF EXISTS public.idx_decision_log_user")
    op.execute("DROP INDEX IF EXISTS public.idx_gaps_scope_kb")
    op.execute("DROP INDEX IF EXISTS public.idx_delivery_scope_open")

    op.execute("ALTER TABLE public.inventory_counts DROP CONSTRAINT IF EXISTS chk_inventory_counts_units")
    op.execute("ALTER TABLE public.knowledge_gaps DROP CONSTRAINT IF EXISTS chk_knowledge_gaps_hits")
    op.execute("ALTER TABLE public.report_schedules DROP CONSTRAINT IF EXISTS fk_report_schedules_owner")
    op.execute("""
        ALTER TABLE public.business_reports
        DROP CONSTRAINT IF EXISTS chk_business_reports_version,
        DROP CONSTRAINT IF EXISTS fk_business_reports_publisher,
        DROP CONSTRAINT IF EXISTS fk_business_reports_reviewer,
        DROP CONSTRAINT IF EXISTS fk_business_reports_author
    """)

    op.execute("ALTER TABLE public.claim_reviews DROP CONSTRAINT IF EXISTS fk_claim_review_claim_scope")
    op.execute("ALTER TABLE public.analytics_warranty_claims DROP CONSTRAINT IF EXISTS uq_awc_scope_id")
    op.execute("ALTER TABLE public.delivery_records DROP CONSTRAINT IF EXISTS fk_delivery_deal_scope")
    op.execute("ALTER TABLE public.analytics_auction_deals DROP CONSTRAINT IF EXISTS uq_aad_scope_id")

    op.execute("DROP TRIGGER IF EXISTS work_order_close ON public.after_sales_work_orders")
    op.execute("""
        CREATE OR REPLACE FUNCTION public.record_work_order_close()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status <> 'closed' THEN
                NEW.closed_at := NULL;
            ELSIF TG_OP = 'INSERT' OR OLD.status <> 'closed' THEN
                NEW.closed_at := COALESCE(NEW.closed_at, statement_timestamp());
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER work_order_close
        BEFORE INSERT OR UPDATE OF status ON public.after_sales_work_orders
        FOR EACH ROW EXECUTE FUNCTION public.record_work_order_close()
    """)

    op.execute("REVOKE EXECUTE ON FUNCTION public.due_business_reports() FROM automind_worker")
    op.execute("GRANT EXECUTE ON FUNCTION public.due_business_reports() TO automind_api")
