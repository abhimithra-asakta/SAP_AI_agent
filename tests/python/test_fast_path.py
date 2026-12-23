"""Rules that read simple first questions without Claude: what they take, and what they leave to Claude."""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent import fast_path, numbers  # noqa: E402

TODAY = date(2026, 4, 15)


@pytest.mark.parametrize("q, period", [
    ("What was our total revenue in FY 2025-26?", ("fiscal_year", 2025)),
    ("Revenue for fy 25-26", ("fiscal_year", 2025)),
    ("Top 10 customers by revenue last financial year", ("relative", "last_fy")),
    ("Month-wise revenue trend", ("none", None)),
    ("Revenue by state for FY 2025-26", ("fiscal_year", 2025)),
    ("Export sales by country in FY 2025-26", ("fiscal_year", 2025)),
    ("How many transformers did we ship by kVA rating in FY 2025-26?", ("fiscal_year", 2025)),
    ("Sales in March", ("month", (2026, 3))),
    ("Sales in December", ("month", (2025, 12))),
    ("Q2 FY 2025-26 revenue", ("fiscal_quarter", (2025, 2))),
    ("Total credit notes issued last year", ("relative", "last_fy")),
])
def test_rules_read_simple_questions(q, period):
    u = fast_path.understand(q, TODAY)
    assert u is not None and u.intent == "data_question" and u.standalone_question == q
    kind, val = period
    assert u.period.type == kind
    if kind == "fiscal_year":
        assert u.period.fy_start_year == val
    elif kind == "relative":
        assert u.period.relative == val
    elif kind == "month":
        assert (u.period.year, u.period.month) == val
    elif kind == "fiscal_quarter":
        assert (u.period.fy_start_year, u.period.quarter) == val


def test_customer_short_names_are_picked_up():
    u = fast_path.understand("DGVCL billing in December", TODAY)
    assert [c.mention for c in u.customers] == ["DGVCL"] and u.period.month == 12


@pytest.mark.parametrize("q", [
    "How much did Southern Power buy last year?",          # a full customer name: Claude matches it
    "Quartel-wise revenue for 25-26",                       # a misheard word
    "Revenue this year vs last year",                       # a comparison
    "What is our margin on 63 kVA transformers?",           # data we do not hold
    "Show open orders",                                     # data we do not hold
    "Revenue in Q2",                                        # which year's Q2?
    "Sales in March and April",                             # two periods
    "Tell me a joke",                                       # not about sales
])
def test_unclear_questions_go_to_claude(q):
    assert fast_path.understand(q, TODAY) is None


def test_greetings_are_answered_by_rules():
    assert fast_path.understand("Hello!", TODAY).intent == "smalltalk"
    assert fast_path.understand("thank you", TODAY).intent == "smalltalk"


def test_markdown_table_formats_and_hides_ids():
    t = numbers.markdown_table(["customer_id", "customer_name", "net_revenue"],
                               [{"customer_id": 1, "customer_name": "A", "net_revenue": 3361264764.93},
                                {"customer_id": 2, "customer_name": "B", "net_revenue": 123456}], limit=1)
    assert t.splitlines()[0] == "| Customer | Net revenue |" and "₹336.13 Cr" in t and "first 1 of 2 rows" in t
    assert numbers.markdown_table(["net_revenue"], [{"net_revenue": 5}]) == ""     # one number: the text says it
