"""Adversarial unit tests for PostgreSQL AST-based SQL guard (P0-1)."""

from __future__ import annotations

import pytest

from app.analytics.sql_guard import SqlPolicyError, validate_and_normalize_readonly_sql


@pytest.mark.parametrize(
    "bad_sql",
    [
        # Direct set_config / current_setting attempts (touches RLS GUC trust boundary)
        "SELECT set_config('app.tenant_id', '01930000-0000-7000-8000-000000000102', true) "
        "FROM v_analytics_vehicle_inventory",
        "SELECT current_setting('app.tenant_id') FROM v_analytics_vehicle_inventory",
        # Subquery / CTE comma-join smuggling non-whitelisted tables
        "SELECT * FROM (SELECT vin FROM v_analytics_vehicle_inventory) t, users",
        "SELECT * FROM (SELECT 1) AS a, public.auth_sessions",
        "WITH c AS (SELECT vin FROM v_analytics_vehicle_inventory) SELECT * FROM c, users",
        # Recursive CTE & LATERAL & system functions
        "WITH RECURSIVE r AS (SELECT 1 UNION ALL SELECT 2 FROM r) "
        "SELECT * FROM v_analytics_vehicle_inventory",
        "SELECT * FROM v_analytics_vehicle_inventory, LATERAL (SELECT * FROM users) x",
        "SELECT pg_sleep(1) FROM v_analytics_vehicle_inventory",
        "SELECT version() FROM v_analytics_vehicle_inventory",
        "SELECT current_user FROM v_analytics_vehicle_inventory",
        "SELECT * FROM pg_catalog.pg_tables",
        "SELECT * FROM information_schema.tables",
        # Union & EXISTS smuggling non-whitelisted tables
        "SELECT vin FROM v_analytics_vehicle_inventory UNION SELECT email FROM public.users",
        "SELECT vin FROM v_analytics_vehicle_inventory WHERE EXISTS (SELECT 1 FROM users)",
        # Row locking & excessive LIMIT & multi-statement
        "SELECT * FROM v_analytics_vehicle_inventory FOR UPDATE",
        "SELECT * FROM v_analytics_vehicle_inventory LIMIT 500",
        "SELECT * FROM v_analytics_vehicle_inventory LIMIT ALL",
        "SELECT * FROM v_analytics_vehicle_inventory; DROP TABLE analytics_vehicle_inventory",
        "SELECT * FROM v_analytics_vehicle_inventory -- trailing comment",
    ],
)
def test_sql_guard_blocks_adversarial_queries(bad_sql: str) -> None:
    with pytest.raises(SqlPolicyError):
        validate_and_normalize_readonly_sql(bad_sql, max_rows=50)


def test_sql_guard_enforces_outermost_limit_even_with_subquery_limit() -> None:
    sql = (
        "SELECT * FROM (SELECT vin, reserve_price_yuan "
        "FROM v_analytics_vehicle_inventory LIMIT 5) t"
    )
    normalized = validate_and_normalize_readonly_sql(sql, max_rows=50)
    assert normalized.endswith("LIMIT 50")

    cte_sql = (
        "WITH top_v AS (SELECT vin, reserve_price_yuan "
        "FROM v_analytics_vehicle_inventory LIMIT 3) "
        "SELECT * FROM top_v"
    )
    cte_norm = validate_and_normalize_readonly_sql(cte_sql, max_rows=25)
    assert cte_norm.endswith("LIMIT 25")


def test_sql_guard_allows_safe_analytical_queries() -> None:
    queries = (
        "SELECT region, COUNT(*) AS cnt, ROUND(AVG(final_price_yuan)::numeric, 2) AS avg_p "
        "FROM public.v_analytics_auction_deals WHERE deal_status = 'completed' GROUP BY region",
        "SELECT i.vin, d.final_price_yuan "
        "FROM v_analytics_vehicle_inventory i "
        "JOIN v_analytics_auction_deals d ON i.vin = d.vin",
        "SELECT vin FROM v_analytics_vehicle_inventory v "
        "WHERE EXISTS (SELECT 1 FROM v_analytics_warranty_claims c WHERE c.vin = v.vin)",
    )
    for q in queries:
        out = validate_and_normalize_readonly_sql(q, max_rows=40)
        assert out.endswith("LIMIT 40")
