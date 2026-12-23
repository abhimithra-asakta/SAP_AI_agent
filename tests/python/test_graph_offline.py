"""Run the whole LangGraph workflow with Claude replaced by canned replies: checks routing, name
matching, retrieval, the SQL guard, execution, the repair loop and conversation memory, at no cost."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent import graph as g, prompts  # noqa: E402
from agent.periods import PeriodSpec  # noqa: E402

FY = PeriodSpec(type="fiscal_year", fy_start_year=2025, phrase="FY 2025-26")


class FakeLLM:
    """Returns the next canned object for each schema, and records what each step was sent."""
    def __init__(self, replies):
        self.replies = {k: list(v) for k, v in replies.items()}
        self.prompts = []

    def __call__(self, system, user, schema, *, effort, max_tokens, thinking="adaptive", track=None):
        self.prompts.append((schema.__name__, user))
        return self.replies[schema.__name__].pop(0)


@pytest.fixture
def run(monkeypatch):
    def _run(replies, question, session="t", today="2026-04-15", fast=False, cache=False):
        fake = FakeLLM(replies)
        monkeypatch.setattr(g.llm, "structured", fake)
        monkeypatch.setattr(g.config, "FAST_UNDERSTAND", fast)     # these tests script Claude's reading
        monkeypatch.setattr(g.config, "ANSWER_CACHE", cache)
        g._GRAPH = None
        return g.ask(question, session_id=session, today=today), fake
    return _run


def test_full_path_with_one_repair(run):
    understand = prompts.Understanding(intent="data_question", standalone_question="APSPDCL revenue FY 2025-26",
                                       period=FY, customers=[prompts.CustomerMention(mention="APSPDCL")])
    bad = prompts.SqlPlan(sql="SELECT SUM(net_value) FROM raw.sales_data_2025", metric_used="net_revenue")
    good = prompts.SqlPlan(sql="SELECT SUM(net_value) AS net_revenue FROM mart.vw_revenue_daily "
                               "WHERE customer_id = 103 AND billing_date BETWEEN '2025-04-01' AND '2026-03-31'",
                           metric_used="net_revenue")
    answer = prompts.Answer(answer="ok", suggestions=["a", "b"])
    r, fake = run({"Understanding": [understand], "SqlPlan": [bad, good], "Answer": [answer]},
                  "How much did APSPDCL buy last FY?")
    assert r["intent"] == "data_question" and r["attempts"] == 2 and r["answer"] == "ok"
    sql_prompts = [u for name, u in fake.prompts if name == "SqlPlan"]
    assert "schema raw is not allowed" in sql_prompts[1]          # the guard's reason reached the repair
    assert '"how": "alias"' in sql_prompts[0] and "Andhra Pradesh" in sql_prompts[0]
    assert "<examples>" in sql_prompts[0] and "Question:" in sql_prompts[0]   # retrieval fed the prompt
    assert r["period"]["start"] == "2025-04-01"


def test_ambiguous_customer_asks(run):
    u = prompts.Understanding(intent="data_question", standalone_question="Southern Power revenue FY 2025-26",
                              period=FY, customers=[prompts.CustomerMention(mention="Southern Power Distribution Company")])
    r, fake = run({"Understanding": [u]}, "How much did Southern Power buy?")
    assert r["intent"] == "clarify" and "Telangana" in r["answer"]
    assert [n for n, _ in fake.prompts] == ["Understanding"]        # no SQL written


def test_period_without_data(run):
    u = prompts.Understanding(intent="data_question", standalone_question="revenue this FY",
                              period=PeriodSpec(type="relative", relative="this_fy"))
    r, _ = run({"Understanding": [u]}, "Revenue this FY?", today="2026-12-21")
    assert r["intent"] == "no_data" and "31 Mar 2026" in r["answer"]


def test_unsupported_and_memory(run):
    u1 = prompts.Understanding(intent="unsupported", standalone_question="open orders",
                               period=PeriodSpec(type="none"), reply="I don't have open order data yet.")
    u2 = prompts.Understanding(intent="smalltalk", standalone_question="thanks",
                               period=PeriodSpec(type="none"), reply="You're welcome!")
    r1, _ = run({"Understanding": [u1]}, "What are my open orders?", session="mem")
    assert r1["intent"] == "unsupported"
    fake = g.llm.structured
    fake2 = FakeLLM({"Understanding": [u2]})
    g.llm.structured = fake2                                           # same graph, same session
    r2 = g.ask("thanks", session_id="mem", today="2026-04-15")
    assert r2["answer"] == "You're welcome!"
    assert "open orders" in fake2.prompts[0][1]                        # earlier turn was in the prompt
    g.llm.structured = fake


def test_gives_up_after_three_bad_queries(run):
    u = prompts.Understanding(intent="data_question", standalone_question="x", period=FY)
    bad = prompts.SqlPlan(sql="DELETE FROM core.dim_date")
    r, _ = run({"Understanding": [u], "SqlPlan": [bad, bad, bad]}, "x")
    assert r["intent"] == "failed" and r["attempts"] == 3


def test_kdp_is_our_plant_not_a_customer(run):
    u = prompts.Understanding(intent="data_question", standalone_question="KDP export sales by country FY 2025-26",
                              period=FY, customers=[prompts.CustomerMention(mention="KDP")])
    plan = prompts.SqlPlan(sql="SELECT country, SUM(net_value) AS net_revenue FROM mart.vw_revenue_daily "
                               "WHERE market = 'export' GROUP BY country")
    r, _ = run({"Understanding": [u], "SqlPlan": [plan], "Answer": [prompts.Answer(answer="ok")]},
               "KDP export sales by country last year")
    assert r["intent"] == "data_question" and r["entities"] == []


TOP_SQL = ("SELECT customer_id, customer_name, state, SUM(net_value) AS net_revenue FROM mart.vw_revenue_daily "
           "WHERE billing_date BETWEEN '2025-04-01' AND '2026-03-31' GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 7")


def test_simple_first_question_skips_claude_understanding(run):
    plan = prompts.SqlPlan(sql=TOP_SQL, metric_used="net_revenue")
    r, fake = run({"SqlPlan": [plan], "Answer": [prompts.Answer(answer="Southern Power led.", closing="Period: FY 2025-26.")]},
                  "Top 7 customers by revenue in FY 2025-26", fast=True)
    assert r["understood_by"] == "rules" and [n for n, _ in fake.prompts] == ["SqlPlan", "Answer"]
    assert r["period"]["start"] == "2025-04-01" and r["period"]["end"] == "2026-03-31"
    # Python added the table between Claude's sentence and closing line; ids are not shown
    assert r["answer"].startswith("Southern Power led.\n\n| Customer | State | Net revenue |")
    assert r["answer"].endswith("Period: FY 2025-26.") and "customer_id" not in r["answer"]
    assert '"table_shown": true' in fake.prompts[-1][1]


def test_repeat_question_is_served_from_saved_answers(run):
    from agent import db
    q = "Top 7 customers by net revenue in FY 2025-26 by state"
    db.query("DELETE FROM meta.answer_cache WHERE question = %s RETURNING 1", (q,))
    try:
        plan = prompts.SqlPlan(sql=TOP_SQL, metric_used="net_revenue")
        r1, f1 = run({"SqlPlan": [plan], "Answer": [prompts.Answer(answer="first")]}, q, session="c1", fast=True, cache=True)
        r2, f2 = run({}, q, session="c2", fast=True, cache=True)          # no canned replies: any Claude call fails
        assert not r1["cached"] and r2["cached"] and f2.prompts == []
        assert r2["answer"] == r1["answer"] and r2["rows"] == r1["rows"] and r2["sql"] == r1["sql"]
    finally:
        db.query("DELETE FROM meta.answer_cache WHERE question = %s RETURNING 1", (q,))
