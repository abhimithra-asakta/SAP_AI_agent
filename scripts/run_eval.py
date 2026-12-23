"""Score the agent on evals/golden.yaml. Each question calls Claude 2 to 4 times, so a full run costs money.

    python scripts/run_eval.py               # all 40
    python scripts/run_eval.py q01 q17       # only ids starting with these
    python scripts/run_eval.py --cache       # allow saved answers (off by default, so runs compare fairly)

Writes evals/results/<timestamp>.json and prints the score; the target is 90% before go-live.
"""
import json
import sys
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import config, db  # noqa: E402
from agent.graph import ask  # noqa: E402

TOLERANCE = 0.005


def numbers_in(rows, limit=10) -> list[float]:
    out = []
    for r in rows[:limit]:
        vals = r.values() if isinstance(r, dict) else r
        for v in vals:
            if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
                out.append(float(v))
    return out


def close(a: float, b: float) -> bool:
    return abs(a - b) <= max(TOLERANCE * abs(a), 0.01)


def grade(q, result) -> tuple[bool, str]:
    expect = q.get("expect")
    intent = result.get("intent")
    if expect:
        return intent == expect, f"expected {expect}, got {intent}"
    if intent != "data_question":
        return False, f"expected an answer, got {intent}: {result.get('answer', '')[:120]}"
    expected = numbers_in(db.query(q["reference"]))
    got = numbers_in(result.get("rows") or [], limit=1000)
    missing = [e for e in expected if not any(close(e, g) for g in got)]
    if missing:
        return False, f"missing {missing[:3]}; agent returned {got[:6]}"
    return True, "numbers match"


def main():
    spec = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text(encoding="utf-8"))
    wanted = [a for a in sys.argv[1:] if not a.startswith("--")]
    config.ANSWER_CACHE = "--cache" in sys.argv
    questions = [q for q in spec["questions"] if not wanted or any(q["id"].startswith(w) for w in wanted)]
    results, passed = [], 0
    for q in questions:
        t0 = time.time()
        try:
            r = ask(q["question"], session_id=f"eval-{q['id']}-{t0}", today=q.get("today", spec["default_today"]))
            ok, why = grade(q, r)
        except Exception as e:
            r, ok, why = {}, False, f"error: {e}"
        passed += ok
        u = r.get("usage") or {"calls": 0, "cost_usd": 0, "input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "steps": []}
        results.append({"id": q["id"], "question": q["question"], "pass": ok, "why": why,
                        "seconds": round(time.time() - t0, 1), "intent": r.get("intent"), "sql": r.get("sql"),
                        "answer": r.get("answer"), "understood_by": r.get("understood_by"), "cached": r.get("cached"),
                        "claude_calls": u["calls"], "cost_usd": u["cost_usd"],
                        "tokens": {k: u[k] for k in ("input", "cache_write", "cache_read", "output")},
                        "steps": u.get("steps", [])})
        print(f"{'PASS' if ok else 'FAIL'}  {q['id']:<32} {time.time() - t0:5.1f}s  ${u['cost_usd']:.4f}  {why}")
    score = passed / len(questions) * 100 if questions else 0
    out = ROOT / "evals" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    secs = sorted(r["seconds"] for r in results)
    summary = {"score": score, "questions": len(results), "avg_seconds": round(sum(secs) / len(secs), 2) if secs else 0,
               "p90_seconds": secs[int(len(secs) * 0.9) - 1] if secs else 0,
               "avg_cost_usd": round(sum(r.get("cost_usd") or 0 for r in results) / len(results), 5) if results else 0,
               "total_cost_usd": round(sum(r.get("cost_usd") or 0 for r in results), 4),
               "avg_output_tokens": round(sum((r.get("tokens") or {}).get("output", 0) for r in results) / len(results)) if results else 0,
               "avg_claude_calls": round(sum(r.get("claude_calls") or 0 for r in results) / len(results), 2) if results else 0,
               "understood_by_rules": sum(1 for r in results if r.get("understood_by") == "rules")}
    out.write_text(json.dumps({**summary, "results": results}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nscore {passed}/{len(questions)} = {score:.0f}% (target 90%); details in {out.relative_to(ROOT)}")
    print(f"time per question: avg {summary['avg_seconds']}s, p90 {summary['p90_seconds']}s | cost: avg ${summary['avg_cost_usd']}, "
          f"total ${summary['total_cost_usd']} | avg output tokens {summary['avg_output_tokens']} | avg Claude calls {summary['avg_claude_calls']}")


if __name__ == "__main__":
    main()
