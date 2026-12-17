"""M8 Expand migration: OCR review tasks, Text2SQL analytics views, and controlled agent approvals.

Revision ID: 0008_m8_ocr_text2sql_agent
Revises: 0007_m6_usage_deepseek
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008_m8_ocr_text2sql_agent"
down_revision: str | Sequence[str] | None = "0007_m6_usage_deepseek"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_M8_TABLES: tuple[str, ...] = (
    "ocr_review_tasks",
    "analytics_vehicle_inventory",
    "analytics_auction_deals",
    "analytics_warranty_claims",
    "agent_tool_approvals",
    "after_sales_work_orders",
)

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    # 1. M8.1 OCR human review queue
    """
    CREATE TABLE public.ocr_review_tasks (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id     uuid NOT NULL,
        project_id    uuid NOT NULL,
        kb_id         uuid NOT NULL,
        document_id   uuid NOT NULL,
        version_id    uuid NOT NULL,
        job_id        uuid NULL,
        engine        varchar(64) NOT NULL,
        confidence    numeric(5,4) NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
        status        varchar(24) NOT NULL DEFAULT 'pending_review'
            CHECK (status IN ('pending_review', 'approved', 'rejected', 'published')),
        extracted_text text NOT NULL,
        reviewed_text text NULL,
        page_count    integer NOT NULL DEFAULT 1 CHECK (page_count >= 1),
        reviewer_id   uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
        review_note   text NULL,
        reviewed_at   timestamptz NULL,
        created_at    timestamptz NOT NULL DEFAULT now(),
        updated_at    timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_ocr_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_ocr_review_kb_status ON public.ocr_review_tasks (tenant_id, project_id, kb_id, status, created_at DESC);",
    # 2. M8.2 Structured automotive analytics base tables
    """
    CREATE TABLE public.analytics_vehicle_inventory (
        id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id          uuid NOT NULL,
        project_id         uuid NOT NULL,
        vin                varchar(32) NOT NULL,
        plate_no           varchar(24) NOT NULL DEFAULT '',
        brand              varchar(64) NOT NULL,
        model_name         varchar(120) NOT NULL,
        model_year         integer NOT NULL,
        fuel_type          varchar(24) NOT NULL CHECK (fuel_type IN ('ice', 'ev', 'phev')),
        mileage_km         integer NOT NULL CHECK (mileage_km >= 0),
        condition_grade    varchar(8) NOT NULL CHECK (condition_grade IN ('A', 'B', 'C', 'D')),
        battery_soh        numeric(5,2) NULL,
        reserve_price_yuan numeric(12,2) NOT NULL CHECK (reserve_price_yuan > 0),
        inventory_days     integer NOT NULL DEFAULT 0 CHECK (inventory_days >= 0),
        region             varchar(64) NOT NULL,
        status             varchar(24) NOT NULL DEFAULT 'in_stock'
            CHECK (status IN ('in_stock', 'in_auction', 'sold', 'withdrawn')),
        created_at         timestamptz NOT NULL DEFAULT now(),
        updated_at         timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, vin),
        CONSTRAINT fk_avi_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_avi_scope_region ON public.analytics_vehicle_inventory (tenant_id, project_id, region, status);",
    """
    CREATE TABLE public.analytics_auction_deals (
        id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id          uuid NOT NULL,
        project_id         uuid NOT NULL,
        deal_no            varchar(48) NOT NULL,
        vin                varchar(32) NOT NULL,
        brand              varchar(64) NOT NULL,
        model_name         varchar(120) NOT NULL,
        fuel_type          varchar(24) NOT NULL CHECK (fuel_type IN ('ice', 'ev', 'phev')),
        region             varchar(64) NOT NULL,
        reserve_price_yuan numeric(12,2) NOT NULL,
        final_price_yuan   numeric(12,2) NULL,
        deal_status        varchar(24) NOT NULL CHECK (deal_status IN ('completed', 'unsold', 'cancelled')),
        delivery_days      integer NULL,
        deal_date          date NOT NULL,
        created_at         timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, deal_no),
        CONSTRAINT fk_aad_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_aad_scope_date ON public.analytics_auction_deals (tenant_id, project_id, deal_date DESC, region);",
    """
    CREATE TABLE public.analytics_warranty_claims (
        id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id         uuid NOT NULL,
        project_id        uuid NOT NULL,
        claim_no          varchar(48) NOT NULL,
        vin               varchar(32) NOT NULL,
        model_name        varchar(120) NOT NULL,
        claim_category    varchar(48) NOT NULL CHECK (
            claim_category IN (
                'battery_three_electric',
                'engine_transmission',
                'structural_refund',
                'general_warranty'
            )
        ),
        claim_amount_yuan numeric(12,2) NOT NULL CHECK (claim_amount_yuan >= 0),
        status            varchar(24) NOT NULL CHECK (status IN ('open', 'approved', 'settled', 'rejected')),
        reported_at       date NOT NULL,
        created_at        timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, claim_no),
        CONSTRAINT fk_awc_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_awc_scope_date ON public.analytics_warranty_claims (tenant_id, project_id, reported_at DESC);",
    # 3. M8.3 Controlled enterprise agent approvals & work orders
    """
    CREATE TABLE public.agent_tool_approvals (
        id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id             uuid NOT NULL,
        project_id            uuid NOT NULL,
        requester_user_id     uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        tool_name             varchar(64) NOT NULL,
        risk_level            varchar(16) NOT NULL CHECK (risk_level IN ('read', 'write')),
        arguments_json        jsonb NOT NULL DEFAULT '{}'::jsonb,
        summary               text NOT NULL DEFAULT '',
        status                varchar(24) NOT NULL DEFAULT 'pending_approval'
            CHECK (status IN ('pending_approval', 'approved_executed', 'rejected', 'failed')),
        approver_user_id      uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
        decision_note         text NULL,
        execution_result_json jsonb NULL,
        request_id            varchar(64) NOT NULL,
        created_at            timestamptz NOT NULL DEFAULT now(),
        decided_at            timestamptz NULL,
        CONSTRAINT fk_ata_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_ata_scope_status ON public.agent_tool_approvals (tenant_id, project_id, status, created_at DESC);",
    """
    CREATE TABLE public.after_sales_work_orders (
        id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id           uuid NOT NULL,
        project_id          uuid NOT NULL,
        order_no            varchar(48) NOT NULL,
        vin                 varchar(32) NOT NULL,
        issue_type          varchar(48) NOT NULL,
        priority            varchar(16) NOT NULL DEFAULT 'normal'
            CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
        description         text NOT NULL,
        estimated_cost_yuan numeric(12,2) NOT NULL DEFAULT 0 CHECK (estimated_cost_yuan >= 0),
        status              varchar(24) NOT NULL DEFAULT 'open'
            CHECK (status IN ('open', 'in_progress', 'closed')),
        created_by          uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        approval_id         uuid NULL REFERENCES public.agent_tool_approvals(id) ON DELETE SET NULL,
        created_at          timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, order_no),
        CONSTRAINT fk_aswo_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT
    );
    """,
    "CREATE INDEX idx_aswo_scope_created ON public.after_sales_work_orders (tenant_id, project_id, created_at DESC);",
    # 4. Security-invoker read-only analytics views
    """
    CREATE VIEW public.v_analytics_vehicle_inventory
    WITH (security_invoker = true) AS
    SELECT
        vin,
        plate_no,
        brand,
        model_name,
        model_year,
        fuel_type,
        mileage_km,
        condition_grade,
        battery_soh,
        reserve_price_yuan,
        inventory_days,
        region,
        status,
        updated_at
    FROM public.analytics_vehicle_inventory;
    """,
    """
    CREATE VIEW public.v_analytics_auction_deals
    WITH (security_invoker = true) AS
    SELECT
        deal_no,
        vin,
        brand,
        model_name,
        fuel_type,
        region,
        reserve_price_yuan,
        final_price_yuan,
        deal_status,
        delivery_days,
        deal_date
    FROM public.analytics_auction_deals;
    """,
    """
    CREATE VIEW public.v_analytics_warranty_claims
    WITH (security_invoker = true) AS
    SELECT
        claim_no,
        vin,
        model_name,
        claim_category,
        claim_amount_yuan,
        status,
        reported_at
    FROM public.analytics_warranty_claims;
    """,
    "GRANT SELECT ON public.v_analytics_vehicle_inventory, public.v_analytics_auction_deals, public.v_analytics_warranty_claims TO automind_api;",
)


def _rls_statements_for_table(table_name: str) -> tuple[str, ...]:
    return (
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table_name} TO automind_api, automind_worker, automind_definer;",
        f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE public.{table_name} FORCE ROW LEVEL SECURITY;",
        (
            f"CREATE POLICY p_definer_{table_name} ON public.{table_name} "
            "FOR ALL TO automind_definer USING (true) WITH CHECK (true);"
        ),
        (
            f"CREATE POLICY p_api_{table_name}_scope ON public.{table_name} "
            "FOR ALL TO automind_api "
            "USING ("
            "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
            "AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid"
            ") "
            "WITH CHECK ("
            "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
            "AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid"
            ");"
        ),
        (
            f"CREATE POLICY p_worker_{table_name}_scope ON public.{table_name} "
            "FOR ALL TO automind_worker "
            "USING ("
            "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
            "AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid"
            ") "
            "WITH CHECK ("
            "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
            "AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid"
            ");"
        ),
    )


def upgrade() -> None:
    """Create M8 OCR, Text2SQL analytics, and agent approval tables with forced RLS."""
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)
    for table_name in _M8_TABLES:
        for stmt in _rls_statements_for_table(table_name):
            op.execute(stmt)


def downgrade() -> None:
    """Drop M8 views and tables in reverse dependency order."""
    op.execute("DROP VIEW IF EXISTS public.v_analytics_warranty_claims;")
    op.execute("DROP VIEW IF EXISTS public.v_analytics_auction_deals;")
    op.execute("DROP VIEW IF EXISTS public.v_analytics_vehicle_inventory;")
    for table_name in reversed(_M8_TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{table_name};")
