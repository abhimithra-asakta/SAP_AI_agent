"""Load the FY 2025-26 sales CSV into Postgres (raw.sales_data_2025).

Reads the connection from DATABASE_URL in the nearest .env (repo root or its parent) (postgresql://user:password@host:port/dbname).
Creates the database if missing, the raw/core/mart/meta schemas and meta.etl_run_log, then
reloads the table, checks the totals against the CSV and records the run in meta.etl_run_log.
"""
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import find_dotenv, load_dotenv
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "sales.csv"
DATASET = "sales_csv"
load_dotenv(find_dotenv())  # nearest .env above the script: the repo root or its parent folder

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    sys.exit("DATABASE_URL missing: create .env first")
CONN = conninfo_to_dict(DATABASE_URL)
DB = CONN.pop("dbname", None) or "sap_ai"

META_DDL = """
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS meta;
CREATE TABLE IF NOT EXISTS meta.etl_run_log (
    run_id         bigserial PRIMARY KEY,
    dataset        text,
    started_at     timestamptz,
    finished_at    timestamptz,
    status         text,          -- success | failed
    rows_read      bigint,
    rows_upserted  bigint,
    from_value     timestamp,     -- earliest business date in the data
    to_value       timestamp,     -- latest business date in the data
    error_message  text
);
"""

DDL = """
DROP TABLE IF EXISTS raw.sales_data_2025;
CREATE TABLE raw.sales_data_2025 (
    segment_name          text,
    sales_date            date        NOT NULL,
    financial_year        text,
    sales_order_number    text        NOT NULL,  -- text: values like 1795S1 exist
    item_no               integer     NOT NULL,
    ordered_qty           numeric(18,3),
    uom                   text,
    material_description  text,
    customer_name         text,
    region_desc           text,
    billing_type_desc     text,
    invoice_number        text        NOT NULL,
    currency              char(3),
    net_value             numeric(18,2),
    gross_value           numeric(18,4),         -- 4 decimals: some source values carry them
    country_name          text,
    mat_gp5_desc          text,
    _loaded_at            timestamptz DEFAULT now(),
    PRIMARY KEY (invoice_number, item_no)
);
"""

COLS = ["segment_name", "sales_date", "financial_year", "sales_order_number", "item_no",
        "ordered_qty", "uom", "material_description", "customer_name", "region_desc",
        "billing_type_desc", "invoice_number", "currency", "net_value", "gross_value",
        "country_name", "mat_gp5_desc"]
AMOUNTS = ["ordered_qty", "net_value", "gross_value"]


def ensure_database():
    with psycopg.connect(dbname="postgres", autocommit=True, **CONN) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DB,)).fetchone():
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
            print(f"created database {DB}")
        else:
            print(f"database {DB} exists")


def fix_mojibake(text: str) -> str:
    """Repair UTF-8 text that was decoded as Latin-1 or Windows-1252 before export ("ADMINISTRACIÃ³N" ->
    "ADMINISTRACIÓN", "SERVIÃ‡OS" -> "SERVIÇOS"). Only when a round trip works; otherwise unchanged."""
    for codec in ("latin-1", "cp1252"):
        try:
            return text.encode(codec).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


def read_csv():
    """Return the CSV as a list of row tuples: exact Decimal amounts, None for blanks."""
    df = pd.read_csv(CSV, dtype=str, keep_default_na=False)
    df.columns = [c.lower() for c in df.columns]
    df = df.apply(lambda s: s.str.strip())
    rows = []
    for rec in df[COLS].to_dict("records"):
        rec = {k: (fix_mojibake(v) if v != "" else None) for k, v in rec.items()}
        rec["sales_date"] = datetime.strptime(rec["sales_date"], "%m/%d/%Y").date()
        rec["item_no"] = int(rec["item_no"])
        for c in AMOUNTS:
            rec[c] = Decimal(rec[c]) if rec[c] is not None else None
        rows.append(tuple(rec[c] for c in COLS))
    return rows


def log_run(started, status, rows_read=None, rows_loaded=None, mn=None, mx=None, error=None):
    with psycopg.connect(dbname=DB, autocommit=True, **CONN) as c:
        c.execute(META_DDL)
        c.execute(
            "INSERT INTO meta.etl_run_log (dataset, started_at, finished_at, status, rows_read,"
            " rows_upserted, from_value, to_value, error_message)"
            " VALUES (%s, %s, now(), %s, %s, %s, %s, %s, %s)",
            (DATASET, started, status, rows_read, rows_loaded, mn, mx, error))


def main():
    started = datetime.now(timezone.utc)
    ensure_database()
    rows = []
    try:
        rows = read_csv()
        net_i = COLS.index("net_value")
        gross_i = COLS.index("gross_value")
        csv_net = sum(r[net_i] for r in rows if r[net_i] is not None)
        csv_gross = sum(r[gross_i] for r in rows if r[gross_i] is not None)
        with psycopg.connect(dbname=DB, **CONN) as c:
            c.execute(META_DDL)
            c.execute(DDL)
            with c.cursor() as cur, cur.copy(
                f"COPY raw.sales_data_2025 ({','.join(COLS)}) FROM STDIN"
            ) as cp:
                for row in rows:
                    cp.write_row(row)
            n, net, gross, mn, mx = c.execute(
                "SELECT count(*), sum(net_value), sum(gross_value), min(sales_date), max(sales_date) "
                "FROM raw.sales_data_2025").fetchone()
            ok = n == len(rows) and net == csv_net and gross == csv_gross
            if not ok:
                c.rollback()
                raise RuntimeError(f"reconciliation MISMATCH: db {n} rows, net {net}, gross {gross};"
                                   f" csv {len(rows)} rows, net {csv_net}, gross {csv_gross}")
            c.commit()
    except Exception as e:
        log_run(started, "failed", rows_read=len(rows), error=str(e))
        raise
    log_run(started, "success", len(rows), n, mn, mx)
    print(f"loaded {n} rows (csv {len(rows)}); net Rs {net / 10**7:.2f} Cr, "
          f"gross Rs {gross / 10**7:.2f} Cr; {mn} to {mx}")
    print("reconciliation: OK (row count, net and gross match the CSV exactly)")


if __name__ == "__main__":
    main()
