# Plan: build the phase 1 sales agent on the FY 2025-26 CSV

Goal: a working sales Q&A agent on local Postgres, built in the docs' order (data → metrics → agent → search), using the CSV until SAP access exists.

What the CSV can and cannot answer: it holds billing lines only (6,458 rows, 5 Apr 2025 to 31 Mar 2026, INR only), with no customer or material codes, no cost and no order or delivery data. Open sales order value and gross margin are therefore out of reach until SAP extraction; the agent says so instead of guessing.

## 0. Unblock and set up
- Postgres connection: use the existing `SAP_AI/.env`, which holds one `DATABASE_URL`; every script and the agent read that single setting (no separate `PGHOST`/`PGUSER`/`PGPASSWORD` variables), and `.env` stays out of git
- Source data: `raw.sales_data_2025` in that database, already loaded (done 21 Dec 2026): 6,458 rows, net ₹1,731.37 Cr exact to the paisa, 5 Apr 2025 to 31 Mar 2026; every later step reads this table
- Gross is stored with 2 decimals, so it is ₹1.15 below the source total (some source values carry 4 decimals); net is exact
- `public.sales_data` (an earlier import with text dates and approximate `real` amounts) is left as is and not used
- Create the `raw`, `core`, `mart` and `meta` schemas and the `meta.etl_run_log` table, so data_freshness has something to read
- Settle the 3 contradictions between the architecture and mapping docs, recorded in the docs:
  - Cancellations: keep both the original and the cancellation and let them net to zero (mapping rule); the CSV has no cancellation rows, so this matters from SAP onward
  - Open orders: use `LFSTA <> 'C'` (delivery status) plus open quantity > 0, per the mapping
  - Production delta: `GREATEST(AUFK.ERDAT, AUFK.AEDAT)`, per the mapping
- Lay out the repo as the architecture says: `sap_extract/`, `transform/`, `agent/`, `tests/`, and replace the template README

## 1. Data model (raw → core → mart)
- `core.dim_date`: fiscal calendar from 1 Apr 2024, April = period 1; working days Monday to Saturday unless the business says otherwise (to confirm)
- `core.dim_customer`: surrogate `customer_id`, keyed on normalised name + state, because one CSV name can be two utilities ("SOUTHERN POWER DISTRIBUTION COMPANY" is 1,530 rows in Andhra Pradesh and 465 in Telangana); merges the two BHEL spellings; domestic/export from `segment_name`; for export customers region = country (the CSV region column holds cities such as Rome and Montevideo)
- `core.dim_material`: surrogate `material_id`; kVA from `mat_gp5_desc`, falling back to the description; spec codes parsed (core, winding, star rating, CNV/CSP); a product class (transformer, spare part, scrap, wire, service) so spare parts with a kVA in `mat_gp5_desc` are not counted as transformers
- `core.fact_billing_item`: net value kept as signed in the CSV (credit memos and returns are already negative, in value and quantity: no sign rule is applied on top); billing type grouped as invoice / supplementary / debit memo / credit memo / return / scrap / service / free of cost
- Returns rebilled: "Credit for Returns" (−₹6.75 Cr) and "Supplementary Invoice" (+₹6.75 Cr) offset exactly; flag the pair so it nets out rather than showing as returns
- Marts: `vw_revenue_daily`, `vw_revenue_monthly_fy`, `vw_customer_revenue`, `vw_product_mix`
- SQL tests: unique keys, no null keys, totals tie back to the CSV (₹1,731.37 Cr net), units tie to invoice quantity
- Built 21 Dec 2026 (`transform/`, `tests/sql/`, `scripts/run_transform.py`; 13 tests pass). Decided while building:
  - kVA comes from the description first: 27 lines of "315 3PH AMT CU RL2 2S ... DTR" are tagged "25 kVA" in the source, and their price confirms 315
  - invoiced_revenue nets returns against the supplementary invoices that rebill them, so rebills are not counted twice: ₹1,689.07 Cr
  - free-of-cost lines (nominal ₹20 to ₹200 transformers and spares) do not count as units; units shipped = 57,297, MVA = 8,950
  - 124 customers in 121 groups: Southern Power, BHEL and Numaligarh Refinery are each billed in two states
  - product classes: transformer, spare part, scrap, material (paint, wire, kraft paper), accessory (OLTC, panels), service

## 2. Metric catalog
- YAML metrics loaded into `meta.metric`:
  - net_revenue: all billing, signed (credit memos and returns negative), as the architecture defines it: ₹1,731.37 Cr for FY 2025-26
  - invoiced_revenue: invoice types only (domestic, direct domestic, export, supplementary): a separate, labelled metric
  - debit_memo_value, credit_memo_value, scrap_revenue, service_revenue
  - units_shipped: invoice types only, unit EA, product class transformer (debit and credit memos carry quantities, about 15,700 and −11,630 units, that are price adjustments, not shipments; scrap is billed in kg)
  - mva_shipped: units_shipped × kVA / 1000, transformers only
  - avg_price_per_unit: invoiced transformer value / units_shipped
- Glossary with synonyms; aliases for short utility names set per state (APSPDCL = Southern Power + Andhra Pradesh, TSSPDCL = Southern Power + Telangana, TSNPDCL, APEPDCL, APCPDCL, DGVCL, PGVCL, UGVCL, MGVCL, KSEB, BHEL), checked with the sales team
- Hinglish terms only if the open language decision says yes

## 3. Agent (step 0 from the retrieval doc: no vector search yet)
- FastAPI service with the Claude API: tools resolve_period, resolve_entity, get_metric, run_sql, data_freshness
- Full metric catalog and mart descriptions inlined in the system prompt
- Period rule: the data ends on 31 Mar 2026 while today is in FY 2026-27, so relative phrases ("this FY", "this month") resolve against the calendar and, when the period has no data, the agent says the data ends on 31 Mar 2026 and offers FY 2025-26
- Entity lookup: alias, exact name, then `word_similarity`, then ask the user (no codes in the CSV); a name in two states asks which one; kVA numbers and years excluded from the "4+ digits is an ID" rule
- run_sql guard: sqlglot, SELECT only, mart/core only, LIMIT 1000, 30 s timeout
- Questions needing order, delivery or cost data get a plain "I don't have that data yet" answer
- Answers in ₹ lakh/crore, stating the period, the definition used and how fresh the data is

## 4. Golden set and evaluation
- 40 sales questions with expected answers taken from the analysis already done (quarterly totals, top 5 customers, March spike, kVA mix), only on what the CSV holds: no open orders, no margin
- Include traps: a utility name in two states, a question about FY 2026-27, units vs debit memo quantities, net vs invoiced revenue
- Automated runner that compares numbers within a tolerance; target 90% before adding anything else

## 5. Interface and next steps
- Web chat page served by FastAPI for the MVP (built; replaced the planned Streamlit page); a dashboard page of the same marts
- Then measure, and add golden-example search (step 2) only if accuracy falls short
- Out of scope for now: SAP extraction over hdbcli (needs system access), Teams, row-level access rules
- Voice: the architecture puts it in phase 1; deferred here until the text agent meets 90%, a scope change to confirm with the architecture's owner

## Open questions for you
- Does "region" mean the state (as in the CSV) or the sales district? Only the state exists in the CSV, so this decides the SAP mapping, not phase 1
- Should debit memos count as revenue by default? (They do in net_revenue; invoiced_revenue leaves them out)
- Are Saturdays working days?
- English only, or Hindi/Hinglish questions too?
