"""Build the agent's knowledge base: setup SQL, then metrics, glossary, schema docs and examples
into meta.knowledge with embeddings, and customer short names into meta.entity_alias.

Every example SQL is checked by the SQL guard and run as the agent would run it; any failure stops
the build, so a broken example never reaches the prompt. Run after scripts/run_transform.py.
"""
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import config, db, sql_guard  # noqa: E402
from agent.embeddings import embed_documents  # noqa: E402

K = config.KNOWLEDGE_DIR


def load(name):
    return yaml.safe_load((K / name).read_text(encoding="utf-8"))


def docs():
    out = []
    for m in load("metrics.yaml"):
        body = (f"Metric {m['name']} ({m['label']}): {m['description']} "
                f"SQL: {m['expression']} FROM {m['source']}, time column {m['time_column']}. Unit: {m['unit']}.")
        out.append(dict(doc_id=f"metric:{m['name']}", kind="metric", title=m["label"], body=body,
                        search_text=f"{m['name'].replace('_', ' ')} {m['label']} {m['description']}", payload=m))
    gl = load("glossary.yaml")
    for t in gl["terms"]:
        words = ", ".join(t["synonyms"])
        out.append(dict(doc_id=f"glossary:{t['term']}", kind="glossary", title=t["term"],
                        body=f"'{t['term']}' (also: {words}) means {t['means']}.",
                        search_text=f"{t['term']} {words}", payload=t))
    for s in load("schema.yaml"):
        cols = "; ".join(f"{k}: {v}" for k, v in s["columns"].items())
        out.append(dict(doc_id=f"schema:{s['table']}", kind="schema", title=s["table"],
                        body=f"{s['table']} - {s.get('use', '')} Grain: {s.get('grain', '')}. Columns: {cols}",
                        search_text=f"{s['table']} {s.get('use', '')} {cols}", payload=s))
    for e in load("examples.yaml"):
        body = f"Question: {e['question']}\nSQL:\n{e['sql'].strip()}"
        if e.get("note"):
            body += f"\nNote: {e['note']}"
        out.append(dict(doc_id=f"example:{e['id']}", kind="example", title=e["question"], body=body,
                        search_text=e["question"], payload=e))
    return out, gl["aliases"]


def check_examples(items):
    for d in items:
        if d["kind"] != "example":
            continue
        sql = sql_guard.check(d["payload"]["sql"])
        db.run_generated_sql(sql)
    print(f"checked  {sum(d['kind'] == 'example' for d in items)} example queries: all pass the guard and run")


def check_aliases(aliases):
    groups = {r["customer_group"] for r in db.query("SELECT DISTINCT customer_group FROM core.dim_customer")}
    missing = [a["alias"] for a in aliases if a["customer_group"] not in groups]
    if missing:
        sys.exit(f"aliases point at unknown customer groups: {missing}")


def main():
    with db.connect() as c:
        c.execute((config.REPO / "agent" / "sql" / "setup.sql").read_text(encoding="utf-8"))
    print("setup    agent/sql/setup.sql")
    items, aliases = docs()
    check_examples(items)
    check_aliases(aliases)
    vectors = embed_documents([d["search_text"] for d in items])
    with db.connect(autocommit=False) as c:
        c.execute("DELETE FROM meta.knowledge")
        for d, v in zip(items, vectors):
            c.execute("INSERT INTO meta.knowledge (doc_id, kind, title, body, search_text, payload, embedding) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                      (d["doc_id"], d["kind"], d["title"], d["body"], d["search_text"],
                       json.dumps(d["payload"]), [float(x) for x in v]))
        c.execute("DELETE FROM meta.entity_alias")
        for a in aliases:
            c.execute("INSERT INTO meta.entity_alias (alias, entity_type, customer_group, state) "
                      "VALUES (upper(%s), 'customer', %s, %s)", (a["alias"], a["customer_group"], a.get("state")))
        c.commit()
    kinds = {}
    for d in items:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    print(f"loaded   {len(items)} knowledge items {kinds}, {len(aliases)} aliases, "
          f"{len(vectors[0])}-dim embeddings; vector search in "
          f"{'Postgres (pgvector)' if db.has_pgvector() else 'Python (pgvector not installed)'}")


if __name__ == "__main__":
    main()
