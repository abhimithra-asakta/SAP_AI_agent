"""Tests that need no Claude calls: SQL guard, periods, number formatting, retrieval, names, eval references.

    python -m pytest tests/python -q
The retrieval, name and reference tests need the database and a built knowledge base.
"""
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent import db, entities, numbers, periods, retrieval, sql_guard  # noqa: E402
from agent.periods import PeriodSpec  # noqa: E402

# ---------- SQL guard ----------

@pytest.mark.parametrize("sql", [
    "SELECT SUM(net_value) FROM mart.vw_revenue_daily",
    "WITH t AS (SELECT * FROM core.fact_billing_item) SELECT count(*) FROM t",
    "SELECT a FROM mart.vw_product_mix UNION SELECT b FROM mart.vw_product_mix",
])
def test_guard_allows_selects(sql):
    assert "LIMIT" in sql_guard.check(sql).upper()


@pytest.mark.parametrize("sql, reason", [
    ("DELETE FROM core.fact_billing_item", "only SELECT"),
    ("UPDATE core.dim_customer SET state = 'x'", "only SELECT"),
    ("DROP TABLE core.dim_date", "only SELECT"),
    ("SELECT * FROM raw.sales_data_2025", "schema raw"),
    ("SELECT * FROM meta.etl_run_log", "schema meta"),
    ("SELECT * FROM pg_catalog.pg_authid", "schema pg_catalog"),
    ("SELECT * FROM vw_revenue_daily", "schema-qualified"),
    ("SELECT pg_sleep(60)", "pg_sleep"),
    ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
    ("SELECT 1; SELECT 2", "exactly one"),
    ("SELECT * INTO core.copy FROM mart.vw_revenue_daily", "INTO"),
    ("SELECT set_config('role', 'postgres', false)", "set_config"),
])
def test_guard_rejects(sql, reason):
    with pytest.raises(sql_guard.UnsafeSQL) as e:
        sql_guard.check(sql)
    assert reason.lower() in str(e.value).lower()


def test_guard_caps_limit():
    assert "LIMIT 1000" in sql_guard.check("SELECT * FROM mart.vw_revenue_daily LIMIT 50000")
    assert "LIMIT 10" in sql_guard.check("SELECT * FROM mart.vw_revenue_daily LIMIT 10")


def test_database_blocks_writes_even_if_guard_missed():
    with pytest.raises(Exception):
        db.run_generated_sql("SELECT 1 FROM raw.sales_data_2025 LIMIT 1")   # agent_reader has no access to raw


# ---------- periods ----------

LO, HI = date(2025, 4, 5), date(2026, 3, 31)


def r(today, **spec):
    return periods.resolve(PeriodSpec(**spec), date.fromisoformat(today), LO, HI)


def test_last_fy():
    p = r("2026-04-15", type="relative", relative="last_fy")
    assert (p.start, p.end, p.label) == (date(2025, 4, 1), date(2026, 3, 31), "FY 2025-26")
    assert "only part" in p.note                     # data starts 5 Apr


def test_this_fy_has_no_data_in_december_2026():
    p = r("2026-12-21", type="relative", relative="this_fy")
    assert p.start == date(2026, 4, 1) and p.note.startswith("No sales data")


def test_quarters():
    assert r("2026-04-15", type="fiscal_quarter", fy_start_year=2025, quarter=4).start == date(2026, 1, 1)
    p = r("2026-04-15", type="relative", relative="last_quarter")
    assert (p.start, p.end) == (date(2026, 1, 1), date(2026, 3, 31))


def test_month_and_last_month():
    assert r("2026-04-15", type="month", year=2026, month=2).end == date(2026, 2, 28)
    p = r("2026-04-10", type="relative", relative="last_month")
    assert (p.start, p.end) == (date(2026, 3, 1), date(2026, 3, 31))


def test_none_period():
    assert r("2026-04-15", type="none") is None


# ---------- numbers ----------

def test_inr_formatting():
    assert numbers.inr(17313744887.87) == "₹1,731.37 Cr"
    assert numbers.inr(452000) == "₹4.52 lakh"
    assert numbers.inr(12345) == "₹12,345"
    assert numbers.inr(-82292000) == "-₹8.23 Cr"
    assert numbers.group_indian(12345678) == "1,23,45,678"


def test_money_columns():
    assert numbers.is_money("net_revenue") and numbers.is_money("avg_price_per_unit")
    assert not numbers.is_money("units_shipped") and not numbers.is_money("share_pct")


# ---------- database-backed: names, retrieval, eval references ----------

def test_alias_resolves_to_one_state():
    m = entities.resolve_customer("APSPDCL")
    assert m.how == "alias" and len(m.matches) == 1 and m.matches[0]["state"] == "Andhra Pradesh"


def test_company_in_two_states_is_ambiguous():
    m = entities.resolve_customer("Southern Power Distribution Company")
    assert m.ambiguous and {x["state"] for x in m.matches} == {"Andhra Pradesh", "Telangana"}


def test_fuzzy_name_with_typo():
    m = entities.resolve_customer("Dakshin Gujrat Vij")
    assert m.matches and m.matches[0]["customer_group"].startswith("DAKSHIN GUJARAT")


def test_hybrid_search_finds_the_right_example():
    hits = retrieval.search("which customers bought the most this half year", ["example"], 3)
    assert "example:top_customers_period" in [h["doc_id"] for h in hits]
    hits = retrieval.search("PV debit notes value", ["metric", "glossary"], 4)
    assert any(h["doc_id"] in ("metric:debit_memo_value", "glossary:debit memo") for h in hits)


def test_every_eval_reference_runs():
    spec = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text(encoding="utf-8"))
    for q in spec["questions"]:
        if "reference" in q:
            assert db.query(q["reference"]), q["id"]
