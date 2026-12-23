"""Hybrid search over meta.knowledge: full-text and vector rankings merged by reciprocal rank fusion.

Full-text catches exact words (APSPDCL, kVA, debit memo); the vector search catches meaning
("how did we do last year" ~ net revenue by fiscal year). Each ranking contributes 1 / (k + rank),
so an item that ranks well in both comes first.
"""
import re

import numpy as np

from . import config, db
from .embeddings import embed_query

WORD = re.compile(r"[A-Za-z0-9]+")


def _or_tsquery(question: str) -> str:
    """'top 5 customers by revenue' -> 'top | 5 | customers | by | revenue' for to_tsquery.
    OR, not AND: a document should match when it shares some words, not all of them."""
    words = [w for w in WORD.findall(question.lower()) if len(w) > 1]
    return " | ".join(dict.fromkeys(words))


def _fulltext_ranking(question: str, kinds: list[str], limit: int) -> list[str]:
    tsq = _or_tsquery(question)
    if not tsq:
        return []
    rows = db.query(
        "SELECT doc_id FROM meta.knowledge, to_tsquery('english', %s) q "
        "WHERE kind = ANY(%s) AND tsv @@ q ORDER BY ts_rank_cd(tsv, q) DESC LIMIT %s",
        (tsq, kinds, limit))
    return [r["doc_id"] for r in rows]


def _vector_ranking(question: str, kinds: list[str], limit: int) -> list[str]:
    qv = embed_query(question)
    if db.has_pgvector():
        literal = "[" + ",".join(f"{x:.6f}" for x in qv) + "]"
        rows = db.query(
            "SELECT doc_id FROM meta.knowledge WHERE kind = ANY(%s) AND embedding IS NOT NULL "
            "ORDER BY embedding::vector <=> %s::vector LIMIT %s", (kinds, literal, limit))
        return [r["doc_id"] for r in rows]
    # No pgvector yet: rank in Python. Fine for a few hundred knowledge items.
    rows = db.query("SELECT doc_id, embedding FROM meta.knowledge "
                    "WHERE kind = ANY(%s) AND embedding IS NOT NULL", (kinds,))
    if not rows:
        return []
    matrix = np.array([r["embedding"] for r in rows], dtype=np.float32)
    order = np.argsort(-(matrix @ qv))[:limit]
    return [rows[i]["doc_id"] for i in order]


def search(question: str, kinds: list[str], top_k: int, pool: int = 20) -> list[dict]:
    """Return the top_k knowledge items of the given kinds, best first, with their scores."""
    scores: dict[str, float] = {}
    for ranking in (_fulltext_ranking(question, kinds, pool), _vector_ranking(question, kinds, pool)):
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (config.RRF_K + rank)
    best = sorted(scores, key=scores.get, reverse=True)[:top_k]
    if not best:
        return []
    rows = {r["doc_id"]: r for r in db.query(
        "SELECT doc_id, kind, title, body, payload FROM meta.knowledge WHERE doc_id = ANY(%s)", (best,))}
    return [{**rows[d], "score": round(scores[d], 4)} for d in best if d in rows]


def context_for(question: str) -> dict:
    """Everything retrieved for one question: worked examples and the metrics that fit."""
    return {
        "examples": search(question, ["example"], config.TOP_EXAMPLES),
        "metrics": search(question, ["metric", "glossary"], config.TOP_METRICS),
    }
