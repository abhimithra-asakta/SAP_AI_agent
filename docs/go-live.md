# Going live on the live PostgreSQL data

Checklist for moving the agent from the CSV-loaded copy to the live sales database (written 22 Dec 2026).

## How data flows today

1. A CSV is loaded into `raw.sales_data_2025` (`scripts/load_sales_csv.py`).
2. `scripts/run_transform.py` rebuilds `core` and `mart`, runs the SQL tests (it rolls everything back if any test fails), and records the run in `meta.etl_run_log` as `transform_sales`.
3. The agent reads only `core` and `mart`.

## Already safe for live data

- Generated SQL runs in a read-only transaction as the `agent_reader` role (SELECT on `core` and `mart` only), with a statement timeout (`agent/db.py`). It cannot change data.
- The data range ("this year", "data up to") is read from `max(billing_date)` in `core.fact_billing_item` on every question, so it moves forward on its own.
- Saved answers (`meta.answer_cache`) are keyed on the latest successful `transform_sales` run. Each new transform run stops old answers from being served.

## Decide first: how does live data arrive?

| Live data… | Effect today | Change needed |
|---|---|---|
| lands in `raw`, then `run_transform.py` runs on a schedule (e.g. hourly) | Works as is | Schedule the transform |
| is written directly into `core` tables by a sync job | Saved answers go stale: a repeat question returns old figures, because no transform run marks the data as changed | Key saved answers on the data itself (`max(billing_date)` and row count), or expire them after a few minutes (`agent/answer_cache.py`, `agent/graph.py` `_data_range`) |

## Worth doing either way

1. **Refresh lookups.** `agent/fast_path.py` `_lookups()` loads customer short names, states and countries once per server start (`lru_cache`). Give it a time limit (e.g. 5 minutes) so new customers and places are recognised without a restart.
2. **Connection pool.** `agent/db.py` opens a new connection for every lookup, and a question makes several. On a remote live server use `psycopg_pool`, so connection setup does not add delay to every question.

## Go-live steps

- [ ] Use a read replica or reporting copy of the live database if one exists, not the main transactional database.
- [ ] Database user: can `SET ROLE agent_reader`, reads `core` and `mart`, and writes only to `meta` (audit log `meta.agent_audit`, saved answers `meta.answer_cache`).
- [ ] Run `agent/sql/setup.sql` once on the new database (creates `meta` tables and columns and the `agent_reader` role grants).
- [ ] Run `scripts/build_knowledge.py` on the new database (knowledge search and `meta.entity_alias`).
- [ ] Put the new `DATABASE_URL` in `.env` (never in git).
- [ ] Choose the data path above and make its change.
- [ ] Do the two "either way" fixes.
- [ ] Run the tests and `scripts/run_eval.py` against the live data and compare with the last result in `evals/results/`.
- [ ] Watch `meta.agent_audit` for the first days: latency, cost per question, failed questions.
