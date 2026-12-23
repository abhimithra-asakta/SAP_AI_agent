"""Saved answers: the same question about the same data gets the same answer, so ask Claude only once.

The key is the question (normalised), the resolved period and comparison dates, the matched customer and
material ids, the time of the last data load and the model. A new data load changes the key, so old
answers are never served for new data. Follow-ups are keyed on Claude's standalone rewrite, which
carries their context. Stored in meta.answer_cache so it survives restarts.
"""
import hashlib
import json
import re

from . import config, db

VERSION = 1                      # bump when the answer format changes, to stop serving old answers
FIELDS = ("answer", "spoken", "suggestions", "sql", "columns", "rows", "metric_used", "assumptions")


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def key(state: dict) -> str:
    ents = sorted(
        (e.get("type") or "", tuple(sorted(str(m.get("customer_id") or m.get("material_id")) for m in e.get("matches") or [])))
        for e in state.get("entities") or [])
    p, c = state.get("period") or {}, state.get("comparison") or {}
    raw = json.dumps({"v": VERSION, "q": _norm(state.get("standalone") or state.get("question")),
                      "p": [p.get("start"), p.get("end")], "c": [c.get("start"), c.get("end")], "e": ents,
                      "data": (state.get("data_range") or {}).get("refreshed"), "m": config.MODEL},
                     sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def get(k: str):
    """The saved answer fields, or None. Counts the hit."""
    try:
        rows = db.query("UPDATE meta.answer_cache SET hits = hits + 1, last_hit = now() WHERE cache_key = %s "
                        "RETURNING payload", (k,))
    except Exception:            # no table yet, database busy: answer normally
        return None
    return rows[0]["payload"] if rows else None


def put(k: str, question: str, state: dict) -> None:
    payload = {f: state.get(f) for f in FIELDS}
    try:
        db.query("INSERT INTO meta.answer_cache (cache_key, question, payload) VALUES (%s, %s, %s) "
                 "ON CONFLICT (cache_key) DO UPDATE SET payload = EXCLUDED.payload, created_at = now() "
                 "RETURNING cache_key", (k, question, json.dumps(payload, default=str)))
    except Exception:
        pass
