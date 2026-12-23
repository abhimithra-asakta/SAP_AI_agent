"""Check model-written SQL before it runs: one read-only SELECT over mart/core tables, with a row limit.

This is the first of two locks; the second is the database itself (read-only transaction, agent_reader
role with SELECT on core and mart only, statement timeout) in db.run_generated_sql.
"""
import sqlglot
from sqlglot import exp

from . import config

# Functions that read files, sleep, change settings or reach other servers.
BLOCKED_FUNCTIONS = {
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "pg_read_file", "pg_read_binary_file", "pg_ls_dir",
    "pg_stat_file", "lo_import", "lo_export", "lo_get", "dblink", "dblink_exec", "set_config",
    "current_setting", "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf", "query_to_xml",
    "pg_advisory_lock", "txid_current", "copy",
}
READ_ONLY_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)


class UnsafeSQL(ValueError):
    """The SQL is not allowed to run; the message says why, in words the model can act on."""


def check(sql: str) -> str:
    """Return the SQL to run (with a LIMIT added if needed), or raise UnsafeSQL."""
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise UnsafeSQL("empty SQL")
    try:
        statements = [s for s in sqlglot.parse(text, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise UnsafeSQL(f"SQL does not parse: {e}") from e
    if len(statements) != 1:
        raise UnsafeSQL("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, READ_ONLY_ROOTS):
        raise UnsafeSQL(f"only SELECT is allowed, got {tree.key.upper()}")

    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
                             exp.Alter, exp.Command, exp.Into, exp.Lock)):
            raise UnsafeSQL(f"{node.key.upper()} is not allowed")
        if isinstance(node, exp.Func):
            name = (node.sql_name() if not isinstance(node, exp.Anonymous) else node.name).lower()
            if name in BLOCKED_FUNCTIONS:
                raise UnsafeSQL(f"function {name} is not allowed")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        schema = (table.db or "").lower()
        name = table.name.lower()
        if not schema:
            if name in cte_names:
                continue
            raise UnsafeSQL(f"table {name} must be schema-qualified (mart.{name} or core.{name})")
        if schema not in config.ALLOWED_SCHEMAS:
            raise UnsafeSQL(f"schema {schema} is not allowed; use mart or core")
        if table.catalog:
            raise UnsafeSQL("cross-database references are not allowed")

    return _with_limit(tree).sql(dialect="postgres")


def _with_limit(tree: exp.Expression) -> exp.Expression:
    """Add LIMIT 1000, or lower an existing limit above it."""
    limit = tree.args.get("limit")
    if limit is not None:
        try:
            value = int(limit.expression.name)
        except (AttributeError, ValueError):
            value = None
        if value is not None and value <= config.ROW_LIMIT:
            return tree
    if isinstance(tree, exp.Select):
        return tree.limit(config.ROW_LIMIT, copy=True)
    return exp.select("*").from_(tree.subquery("q")).limit(config.ROW_LIMIT)
