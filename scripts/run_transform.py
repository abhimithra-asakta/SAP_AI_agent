"""Build core and mart from raw.sales_data_2025, then run the SQL tests.

Runs transform/core/*.sql then transform/mart/*.sql in file-name order, all in one transaction,
then every tests/sql/*.sql. A test is a query that returns the failing rows: no rows = pass.
If any test fails, the whole build is rolled back, so core and mart never hold untested data.
The run is recorded in meta.etl_run_log as dataset 'transform_sales'.

Reads the connection from DATABASE_URL in the nearest .env (repo root or its parent).
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from dotenv import find_dotenv, load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATASET = "transform_sales"
load_dotenv(find_dotenv())  # nearest .env above the script: the repo root or its parent folder

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    sys.exit("DATABASE_URL missing: create .env first")


def sql_files(folder):
    return sorted((ROOT / folder).glob("*.sql"))


def log_run(started, status, rows=None, error=None):
    with psycopg.connect(DATABASE_URL, autocommit=True) as c:
        c.execute(
            "INSERT INTO meta.etl_run_log (dataset, started_at, finished_at, status, rows_upserted,"
            " from_value, to_value, error_message)"
            " SELECT %s, %s, now(), %s, %s, min(sales_date), max(sales_date), %s"
            " FROM raw.sales_data_2025",
            (DATASET, started, status, rows, error))


def main():
    started = datetime.now(timezone.utc)
    failures = []
    try:
        with psycopg.connect(DATABASE_URL) as c:
            for f in sql_files("transform/core") + sql_files("transform/mart"):
                c.execute(f.read_text(encoding="utf-8"))
                print(f"built  {f.relative_to(ROOT).as_posix()}")
            for f in sql_files("tests/sql"):
                cur = c.execute(f.read_text(encoding="utf-8"))
                bad = cur.fetchall()
                if bad:
                    cols = [d.name for d in cur.description]
                    failures.append(f.name)
                    print(f"FAIL   {f.name}: {len(bad)} row(s)")
                    for row in bad[:10]:
                        print("         ", dict(zip(cols, row)))
                else:
                    print(f"pass   {f.name}")
            if failures:
                c.rollback()
            else:
                rows = c.execute("SELECT count(*) FROM core.fact_billing_item").fetchone()[0]
                c.commit()
    except Exception as e:
        log_run(started, "failed", error=str(e))
        raise
    if failures:
        log_run(started, "failed", error="tests failed: " + ", ".join(failures))
        sys.exit(f"{len(failures)} test(s) failed; build rolled back, core and mart unchanged")
    log_run(started, "success", rows)
    print(f"all tests passed; core and mart committed ({rows} billing lines)")


if __name__ == "__main__":
    main()
