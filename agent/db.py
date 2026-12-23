"""Database access: a service connection for lookups, and a locked-down path for generated SQL."""
from contextlib import contextmanager
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from . import config


@contextmanager
def connect(autocommit: bool = True):
    with psycopg.connect(config.require_database_url(), autocommit=autocommit, row_factory=dict_row) as conn:
        yield conn


def query(sql: str, params=None) -> list[dict]:
    """Run trusted SQL written in this code base (never model output)."""
    with connect() as c:
        return c.execute(sql, params).fetchall()


def run_generated_sql(sql: str) -> tuple[list[str], list[dict]]:
    """Run model-written SQL that has already passed sql_guard, with database-side limits too:
    a read-only transaction, the agent_reader role (SELECT on core and mart only) and a timeout.
    Rolled back afterwards, whatever happens."""
    with psycopg.connect(config.require_database_url(), row_factory=dict_row) as c:
        try:
            c.execute("SET TRANSACTION READ ONLY")
            c.execute("SET LOCAL ROLE agent_reader")
            c.execute(f"SET LOCAL statement_timeout = {int(config.STATEMENT_TIMEOUT_MS)}")
            cur = c.execute(sql)
            cols = [d.name for d in cur.description] if cur.description else []
            rows = cur.fetchmany(config.ROW_LIMIT)
            return cols, rows
        finally:
            c.rollback()


def has_pgvector() -> bool:
    return bool(query("SELECT 1 AS ok FROM pg_extension WHERE extname = 'vector'"))


def to_plain(value):
    """Decimal and dates to JSON-friendly values for prompts and the API."""
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value
