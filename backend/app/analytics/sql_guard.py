"""Strict read-only SQL whitelist & PostgreSQL AST guard for Text2SQL analytics."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.core.errors import AppError

ALLOWED_ANALYTICS_VIEWS: frozenset[str] = frozenset(
    {
        "v_analytics_vehicle_inventory",
        "v_analytics_auction_deals",
        "v_analytics_warranty_claims",
    }
)

ALLOWED_READONLY_SQL_FUNCTIONS: frozenset[str] = frozenset(
    {
        "abs",
        "age",
        "avg",
        "btrim",
        "case",
        "cast",
        "ceil",
        "ceiling",
        "char_length",
        "coalesce",
        "concat",
        "concat_ws",
        "count",
        "current_date",
        "current_timestamp",
        "date_part",
        "date_trunc",
        "exists",
        "extract",
        "floor",
        "greatest",
        "if",
        "interval",
        "least",
        "left",
        "length",
        "lower",
        "ltrim",
        "max",
        "min",
        "mod",
        "now",
        "nullif",
        "position",
        "power",
        "replace",
        "right",
        "round",
        "rtrim",
        "split_part",
        "sqrt",
        "strpos",
        "substr",
        "substring",
        "sum",
        "timestamp_trunc",
        "to_char",
        "trim",
        "trunc",
        "upper",
    }
)

_FORBIDDEN_FUNCTION_NAMES: frozenset[str] = frozenset(
    {
        "set_config",
        "current_setting",
        "version",
        "current_user",
        "session_user",
        "user",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "dblink",
        "dblink_exec",
        "lo_import",
        "lo_export",
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "txid_current",
    }
)

_FORBIDDEN_FUNC_PREFIXES: tuple[str, ...] = ("pg_", "lo_", "dblink")

_FORBIDDEN_NODE_TYPES: tuple[type[exp.Expr], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Set,
    exp.Merge,
    exp.Copy,
    exp.Lock,
    exp.Into,
    exp.Lateral,
    exp.Show,
    exp.Execute,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.TruncateTable,
)

_CODE_FENCE_RE = re.compile(r"^```(?:sql)?\s*([\s\S]*?)\s*```$", re.IGNORECASE)
_STRING_LITERAL_RE = re.compile(r"'(?:''|[^'])*'")


class SqlPolicyError(AppError):
    """Raised when generated or requested SQL violates read-only whitelist policy."""

    def __init__(self, message: str) -> None:
        super().__init__(
            status_code=400,
            code="SQL_POLICY_VIOLATION",
            message=message,
        )


def _strip_outer_quotes(identifier: str) -> str:
    return identifier.strip().strip('"')


def _parse_single_readonly_statement(cleaned: str) -> exp.Select | exp.Union:
    try:
        statements = sqlglot.parse(cleaned, read="postgres")
    except ParseError as exc:
        raise SqlPolicyError(f"Invalid PostgreSQL syntax: {exc}") from exc

    if len(statements) != 1 or statements[0] is None:
        raise SqlPolicyError("Exactly one single SQL statement is allowed")

    root = statements[0]
    if not isinstance(root, (exp.Select, exp.Union)):
        raise SqlPolicyError("Only SELECT or WITH CTE read-only queries are allowed")
    return root


def _collect_cte_names(root: exp.Expr) -> set[str]:
    cte_names: set[str] = set()
    for node in root.walk():
        if isinstance(node, exp.With) and node.args.get("recursive"):
            raise SqlPolicyError("Recursive CTE queries (WITH RECURSIVE) are forbidden")
        if isinstance(node, exp.CTE):
            cte_body = node.this
            if not isinstance(cte_body, (exp.Select, exp.Union)):
                raise SqlPolicyError("CTE body must be a SELECT or UNION query")
            alias = _strip_outer_quotes(node.alias).lower()
            if alias:
                cte_names.add(alias)
    return cte_names


def _validate_function_node(node: exp.Func) -> None:
    if isinstance(node, (exp.Binary, exp.Unary)):
        return
    if isinstance(node, exp.Anonymous):
        func_name = _strip_outer_quotes(str(node.name)).lower()
    else:
        func_name = node.sql_name().strip().lower()

    if (
        not func_name
        or func_name in _FORBIDDEN_FUNCTION_NAMES
        or func_name.startswith(_FORBIDDEN_FUNC_PREFIXES)
    ):
        raise SqlPolicyError(f"Forbidden SQL function detected: {func_name or 'unknown'}")

    if func_name not in ALLOWED_READONLY_SQL_FUNCTIONS:
        raise SqlPolicyError(f"SQL function '{func_name}' is not in the read-only allowlist")


def _extract_limit_value(limit_node: exp.Limit) -> int:
    expr = limit_node.expression
    if not isinstance(expr, exp.Literal) or expr.is_string:
        raise SqlPolicyError("Query LIMIT must be a positive integer literal")
    try:
        val = int(str(expr.this))
    except ValueError as exc:
        raise SqlPolicyError("Query LIMIT must be a positive integer literal") from exc
    if val <= 0:
        raise SqlPolicyError("Query LIMIT must be positive")
    return val


def validate_and_normalize_readonly_sql(raw_sql: str, *, max_rows: int = 100) -> str:
    """Validate SQL via PostgreSQL AST is a single SELECT against whitelisted analytics views."""
    if max_rows <= 0:
        raise SqlPolicyError("max_rows must be positive")

    cleaned = raw_sql.strip()
    fence = _CODE_FENCE_RE.match(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    if not cleaned:
        raise SqlPolicyError("Generated SQL is empty")

    sql_no_strings = _STRING_LITERAL_RE.sub("''", cleaned)
    if (
        ";" in sql_no_strings
        or "--" in sql_no_strings
        or "/*" in sql_no_strings
        or "*/" in sql_no_strings
    ):
        raise SqlPolicyError("Multiple statements or SQL comments are forbidden")

    root = _parse_single_readonly_statement(cleaned)
    cte_names = _collect_cte_names(root)

    whitelisted_hits = 0
    for node in root.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise SqlPolicyError(f"Forbidden SQL construct detected: {type(node).__name__}")

        if isinstance(node, exp.Join):
            # Reject implicit comma joins (`FROM a, b` or `FROM (SELECT ...) t, users`)
            if (
                not node.args.get("on")
                and not node.args.get("using")
                and not node.args.get("kind")
                and not node.args.get("side")
            ):
                raise SqlPolicyError(
                    "Implicit comma joins are forbidden; use explicit JOIN on allowed views"
                )
            continue

        if isinstance(node, exp.Func):
            _validate_function_node(node)
            continue

        if isinstance(node, exp.Limit):
            limit_val = _extract_limit_value(node)
            if limit_val > max_rows:
                raise SqlPolicyError(f"Query LIMIT exceeds allowed maximum of {max_rows} rows")
            continue

        if isinstance(node, exp.Table):
            if node.catalog:
                raise SqlPolicyError(f"Cross-catalog relation is forbidden: {node.sql('postgres')}")
            schema = _strip_outer_quotes(node.db).lower() if node.db else ""
            rel_name = _strip_outer_quotes(node.name).lower()
            if not rel_name:
                continue
            if schema and schema != "public":
                raise SqlPolicyError(
                    f"Cross-schema relation is forbidden: {schema}.{rel_name}"
                )
            if not schema and rel_name in cte_names:
                continue
            if rel_name in ALLOWED_ANALYTICS_VIEWS:
                whitelisted_hits += 1
                continue
            raise SqlPolicyError(
                f"Relation '{node.sql('postgres')}' is not in the whitelisted analytics views"
            )

    if whitelisted_hits == 0:
        raise SqlPolicyError("Query must reference at least one whitelisted analytics view")

    outer_limit = root.args.get("limit")
    if outer_limit is None:
        normalized = root.limit(max_rows)
        return normalized.sql(dialect="postgres")

    outer_val = _extract_limit_value(outer_limit)
    if outer_val > max_rows:
        raise SqlPolicyError(f"Query LIMIT exceeds allowed maximum of {max_rows} rows")

    return root.sql(dialect="postgres")
