"""The LangGraph workflow: one sales question in, one answer out.

    start -> understand -> (smalltalk / unsupported) -------------------------------> reply -> audit
                        -> resolve -> (ambiguous name / no data in period) ---------> reply -> audit
                                   -> retrieve -> generate_sql -> (clarification) --> reply -> audit
                                                      ^   |
                                         repair (max 2)   v
                                                   validate -> execute -> answer ---------> audit

Claude is called in three nodes only (understand, generate_sql, answer). Dates, name matching,
retrieval, SQL checking, execution and all arithmetic are plain code. Conversation memory is the
LangGraph checkpointer, keyed by session id.

Speed-ups: simple first questions are read by rules (fast_path) instead of Claude; the knowledge search
starts in the background while the question is being understood; a question already answered for the
same data is served from meta.answer_cache; the answer step writes only sentences (Python adds the table)
and does not think up front.
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, Optional, TypedDict

import anthropic
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from . import answer_cache, config, db, entities, fast_path, llm, numbers, periods, prompts, retrieval, sql_guard

HISTORY_TURNS = 6


class State(TypedDict, total=False):
    # kept across turns
    session_id: str
    history: list[dict]                     # [{"question", "answer"}], last HISTORY_TURNS
    # per question
    question: str
    today: str
    started: float
    intent: str
    standalone: str
    period: Optional[dict]
    comparison: Optional[dict]
    entities: list[dict]
    retrieved: dict
    sql: Optional[str]
    metric_used: Optional[str]
    assumptions: list[str]
    attempts: int
    error: Optional[str]
    columns: list[str]
    rows: list[dict]
    answer: str
    spoken: str
    suggestions: list[str]
    data_range: dict
    understood_by: str                      # rules | claude
    cached: bool                            # served from meta.answer_cache
    usage: dict                             # Claude calls, tokens and cost for this question


# ---------- helpers ----------

def _data_range() -> dict:
    r = db.query("SELECT min(billing_date) AS start, max(billing_date) AS end FROM core.fact_billing_item")[0]
    fresh = db.query("SELECT max(finished_at) AS at FROM meta.etl_run_log "
                     "WHERE status = 'success' AND dataset = 'transform_sales'")
    return {"start": r["start"].isoformat(), "end": r["end"].isoformat(),
            "refreshed": fresh[0]["at"].isoformat() if fresh and fresh[0]["at"] else None}


def _history_text(history: list[dict]) -> str:
    if not history:
        return "(no earlier turns)"
    return "\n".join(f"User: {h['question']}\nAssistant: {h['answer'][:600]}" for h in history)


def _data_block(obj: Any) -> str:
    return "<data>\n" + json.dumps(obj, ensure_ascii=False, indent=1, default=str) + "\n</data>"


# Knowledge search started in the background while the question is being understood (first turns only:
# then the question itself is a good search text). Keyed by session and start time; not kept in the state,
# because the state is saved by the checkpointer and a running search cannot be.
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="prefetch")
_PREFETCH: dict = {}
# Claude usage of each running question, by the same key. Nodes may run on different threads (the web
# server streams them), so a per-thread or per-context counter would lose calls.
_USAGE: dict = {}


def _track(state: State) -> list:
    return _USAGE.setdefault((state.get("session_id"), state.get("started")), [])


# ---------- nodes ----------

def start(state: State) -> State:
    """Clear the previous question's working fields; keep session and history."""
    started = time.time()
    if not state.get("history") and len(state["question"].split()) > 1:
        _PREFETCH[(state.get("session_id"), started)] = _POOL.submit(retrieval.context_for, state["question"])
    return {"today": state.get("today") or date.today().isoformat(), "started": started,
            "understood_by": "", "cached": False,
            "intent": "", "standalone": "", "period": None, "comparison": None, "entities": [],
            "retrieved": {}, "sql": None, "metric_used": None, "assumptions": [], "attempts": 0,
            "error": None, "columns": [], "rows": [], "answer": "", "spoken": "", "suggestions": [],
            "data_range": _data_range(), "history": state.get("history", [])}


def understand(state: State) -> State:
    today = date.fromisoformat(state["today"])
    u = None
    if config.FAST_UNDERSTAND and not state["history"]:
        u = fast_path.understand(state["question"], today)       # simple first questions: no Claude call
    by = "rules" if u else "claude"
    if u is None:
        user = (f"Today is {state['today']}.\n<conversation>\n{_history_text(state['history'])}\n</conversation>\n"
                f"<message>\n{state['question']}\n</message>")
        u = llm.structured(prompts.UNDERSTAND_SYSTEM, user, prompts.Understanding,
                           effort=config.EFFORT_UNDERSTAND, max_tokens=4000, thinking=config.THINKING_UNDERSTAND,
                           track=_track(state))
    out: State = {"intent": u.intent, "standalone": u.standalone_question or state["question"], "understood_by": by}
    if u.intent != "data_question":
        out["answer"] = u.reply or "I can help with sales questions: revenue, customers, products and units shipped."
        return out
    dr = state["data_range"]
    lo, hi = date.fromisoformat(dr["start"]), date.fromisoformat(dr["end"])
    p = periods.resolve(u.period, today, lo, hi)
    c = periods.resolve(u.comparison_period, today, lo, hi)
    out["period"] = p.as_dict() if p else None
    out["comparison"] = c.as_dict() if c else None
    out["entities"] = ([{"kind": "customer", **cm.model_dump()} for cm in u.customers]
                       + [{"kind": "material", "mention": m} for m in u.materials])
    return out


def resolve(state: State) -> State:
    """Match names to ids. Stop with a question when a name fits several customers, or no data exists."""
    resolved = []
    for e in state["entities"]:
        if e["kind"] == "customer" and _is_own_plant(e["mention"]):
            continue                        # KDP / Kadapa is us, the seller: no customer filter
        if e["kind"] == "customer":
            m = entities.resolve_customer(e["mention"], e.get("state"))
            if m.ambiguous and not _asks_for_company_total(state["standalone"]):
                options = ", ".join(f"{x['customer_name'].title()} ({x['state'] or x['country']})" for x in m.matches)
                return {"answer": f"'{e['mention']}' matches more than one customer: {options}. "
                                  "Which one do you mean, or should I combine them?",
                        "entities": resolved + [m.as_dict()], "intent": "clarify"}
            if m.how == "none":
                return {"answer": f"I couldn't find a customer matching '{e['mention']}'. "
                                  "Could you give the full name or the state?", "intent": "clarify"}
        else:
            m = entities.resolve_material(e["mention"])
        resolved.append(m.as_dict())
    out: State = {"entities": resolved}
    p = state.get("period")
    if p and p["note"].startswith("No sales data"):
        dr = state["data_range"]
        fmt = lambda d: date.fromisoformat(d).strftime("%d %b %Y").lstrip("0")  # noqa: E731
        out.update(intent="no_data", answer=(
            f"{p['note']} Data for later periods will appear once newer billing is loaded. "
            f"Would you like the same figures for FY 2025-26 ({fmt(dr['start'])} to {fmt(dr['end'])})?"),
            suggestions=["Same question for FY 2025-26", "Month-wise revenue for FY 2025-26"])
        return out
    if config.ANSWER_CACHE:                 # asked before about the same data: reuse the answer
        saved = answer_cache.get(answer_cache.key({**state, **out}))
        if saved:
            out.update({f: saved.get(f) for f in answer_cache.FIELDS}, cached=True, intent="data_question")
    return out


OWN_PLANT = {"KDP", "KADAPA", "KADAPA PLANT", "KDP PLANT", "KADAPA UNIT", "KDP-DOMESTIC SALES", "KDP-EXPORT SALES",
             "KDP DOMESTIC", "KDP EXPORT", "OUR PLANT"}


def _is_own_plant(mention: str) -> bool:
    return " ".join(mention.upper().split()) in OWN_PLANT


def _asks_for_company_total(question: str) -> bool:
    q = question.lower()
    return any(w in q for w in ("total", "both states", "across", "combined", "overall", "all states"))


def retrieve(state: State) -> State:
    fut = _PREFETCH.pop((state.get("session_id"), state["started"]), None)
    if fut is not None and not state["history"]:
        try:
            return {"retrieved": fut.result(timeout=30)}
        except Exception:
            pass                            # search again below
    return {"retrieved": retrieval.context_for(state["standalone"])}


def generate_sql(state: State) -> State:
    r = state["retrieved"]
    examples = "\n\n".join(x["body"] for x in r.get("examples", []))
    metrics = "\n".join(x["body"] for x in r.get("metrics", []))
    context = {"period": state.get("period"), "comparison_period": state.get("comparison"),
               "entities": state.get("entities"), "data_covers": state["data_range"]}
    parts = [f"<examples>\n{examples}\n</examples>",
             f"Most relevant metric and glossary entries:\n{metrics}",
             "Resolved for this question (use these exact dates and ids):\n" + _data_block(context),
             f"<question>\n{state['standalone']}\n</question>"]
    if state.get("error"):
        parts.append(f"The previous attempt failed.\nSQL:\n{state.get('sql')}\nError: {state['error']}\n"
                     "Write a corrected query.")
    plan: prompts.SqlPlan = llm.structured(prompts.sql_system(), "\n\n".join(parts), prompts.SqlPlan,
                                           effort=config.EFFORT_SQL, max_tokens=16000, thinking=config.THINKING_SQL,
                                           track=_track(state))
    out: State = {"attempts": state.get("attempts", 0) + 1, "metric_used": plan.metric_used,
                  "assumptions": plan.assumptions, "sql": plan.sql, "error": None}
    if not plan.sql:
        out.update(intent="clarify", answer=plan.clarification or
                   "I couldn't turn that into a query. Could you say it another way?")
    return out


def validate(state: State) -> State:
    try:
        return {"sql": sql_guard.check(state["sql"]), "error": None}
    except sql_guard.UnsafeSQL as e:
        return {"error": f"rejected by the SQL guard: {e}"}


def execute(state: State) -> State:
    try:
        cols, rows = db.run_generated_sql(state["sql"])
        rows = [{k: db.to_plain(v) for k, v in r.items()} for r in rows]   # plain values for the checkpointer
        return {"columns": cols, "rows": rows, "error": None}
    except Exception as e:                  # database error text goes back to the model to repair
        return {"error": f"database error: {str(e).splitlines()[0][:400]}"}


def answer(state: State) -> State:
    """Claude writes the sentences; Python adds the table of results under them (exact numbers, and far
    fewer tokens for Claude to write)."""
    cols, rows = state["columns"], state["rows"]
    shown = [{c: numbers.format_cell(c, r[c]) for c in numbers.table_columns(cols)} for r in rows[:25]]
    table = numbers.markdown_table(cols, rows, limit=config.TABLE_ROWS)
    payload = {
        "question": state["standalone"],
        "table_shown": bool(table),
        "period": state.get("period"),
        "comparison_period": state.get("comparison"),
        "definition": state.get("metric_used"),
        "assumptions": state.get("assumptions"),
        "row_count": len(rows),
        "rows": shown,
        "computed_facts": numbers.facts(cols, rows),
        "data_covers": state["data_range"],
    }
    a: prompts.Answer = llm.structured(prompts.ANSWER_SYSTEM, _data_block(payload), prompts.Answer,
                                       effort=config.EFFORT_ANSWER, max_tokens=4000, thinking=config.THINKING_ANSWER,
                                       track=_track(state))
    text = "\n\n".join(x for x in (a.answer.strip(), table, (a.closing or "").strip()) if x)
    out: State = {"answer": text, "spoken": a.spoken, "suggestions": a.suggestions[:3]}
    if config.ANSWER_CACHE:
        answer_cache.put(answer_cache.key(state), state["standalone"], {**state, **out})
    return out


def give_up(state: State) -> State:
    return {"intent": "failed",
            "answer": "I couldn't build a working query for that after a few tries. Could you rephrase it, "
                      "or narrow it down (a period, a customer, a product)?"}


def audit(state: State) -> State:
    history = (state.get("history", []) + [{"question": state["question"], "answer": state.get("answer", "")}])
    fut = _PREFETCH.pop((state.get("session_id"), state.get("started")), None)
    if fut is not None:
        fut.cancel()                        # not needed (small talk, a saved answer, a clarification)
    u = llm.summarize(_USAGE.pop((state.get("session_id"), state.get("started")), []))
    try:
        db.query(
            "INSERT INTO meta.agent_audit (session_id, question, intent, period, entities, retrieved, sql_text, "
            "row_count, attempts, answer, error, latency_ms, understood_by, cached, claude_calls, output_tokens, "
            "cost_usd) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING audit_id",
            (state.get("session_id"), state["question"], state.get("intent"), json.dumps(state.get("period")),
             json.dumps(state.get("entities"), default=str),
             [x["doc_id"] for k in ("examples", "metrics") for x in state.get("retrieved", {}).get(k, [])],
             state.get("sql"), len(state.get("rows") or []), state.get("attempts", 0), state.get("answer"),
             state.get("error"), int((time.time() - state["started"]) * 1000), state.get("understood_by") or None,
             bool(state.get("cached")), u["calls"], u["output"], u["cost_usd"]))
    except Exception:                       # the answer matters more than the audit row
        pass
    return {"history": history[-HISTORY_TURNS:], "usage": {k: v for k, v in u.items() if k != "per_call"} | {
        "steps": [{k: c[k] for k in ("step", "seconds", "output", "cost_usd")} for c in u["per_call"]]}}


# ---------- routing ----------

def after_understand(state: State) -> str:
    return "resolve" if state["intent"] == "data_question" else "audit"


def after_resolve(state: State) -> str:
    return "audit" if state.get("cached") or state.get("intent") in ("clarify", "no_data") else "retrieve"


def after_generate(state: State) -> str:
    return "audit" if state.get("intent") == "clarify" else "validate"


def after_check(state: State) -> str:
    if not state.get("error"):
        return "next"
    return "generate_sql" if state.get("attempts", 0) < config.MAX_SQL_ATTEMPTS else "give_up"


def build(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("start", start), ("understand", understand), ("resolve", resolve),
                     ("retrieve", retrieve), ("generate_sql", generate_sql), ("validate", validate),
                     ("execute", execute), ("answer", answer), ("give_up", give_up), ("audit", audit)]:
        g.add_node(name, fn)
    g.add_edge(START, "start")
    g.add_edge("start", "understand")
    g.add_conditional_edges("understand", after_understand, ["resolve", "audit"])
    g.add_conditional_edges("resolve", after_resolve, ["retrieve", "audit"])
    g.add_edge("retrieve", "generate_sql")
    g.add_conditional_edges("generate_sql", after_generate, ["validate", "audit"])
    g.add_conditional_edges("validate", after_check,
                            {"next": "execute", "generate_sql": "generate_sql", "give_up": "give_up"})
    g.add_conditional_edges("execute", after_check,
                            {"next": "answer", "generate_sql": "generate_sql", "give_up": "give_up"})
    g.add_edge("answer", "audit")
    g.add_edge("give_up", "audit")
    g.add_edge("audit", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


_GRAPH = None


def graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build()
    return _GRAPH


def ask(question: str, session_id: str = "default", today: Optional[str] = None) -> dict:
    """Run one question through the graph; returns the answer, suggestions, SQL and what was used."""
    try:
        s = graph().invoke({"question": question, "session_id": session_id, "today": today},
                           config={"configurable": {"thread_id": session_id}})
    except (llm.LLMError, anthropic.APIError) as e:
        return {"answer": "Sorry, I couldn't answer that just now. Please try again in a moment.",
                "suggestions": [], "intent": "error", "sql": None, "rows": [], "columns": [],
                "period": None, "entities": None, "metric_used": None, "assumptions": [],
                "attempts": 0, "error": str(e)}
    return {"answer": s.get("answer"), "spoken": s.get("spoken") or "", "suggestions": s.get("suggestions", []),
            "intent": s.get("intent"),
            "sql": s.get("sql"), "rows": s.get("rows", []),
            "columns": s.get("columns", []), "period": s.get("period"), "entities": s.get("entities"),
            "metric_used": s.get("metric_used"), "assumptions": s.get("assumptions"),
            "attempts": s.get("attempts", 0), "error": s.get("error"),
            "understood_by": s.get("understood_by"), "cached": bool(s.get("cached")), "usage": s.get("usage") or {}}
