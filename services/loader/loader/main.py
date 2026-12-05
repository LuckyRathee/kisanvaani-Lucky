"""Loads the data pack into Postgres.

Runs once when `docker compose up` starts, then exits. Steps:
  1. wait for Postgres
  2. run db/schema.sql (tables, row-level security, app role)
  3. load every CSV in data-pack/structured
  4. run the data quality checks, save them to data_issues, flag bad rows
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg import sql

from loader.checks import run_all

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SCHEMA_FILE = Path(os.environ.get("SCHEMA_FILE", "/schema/schema.sql"))

# Columns stored as Postgres arrays (pipe-separated in the CSVs).
LIST_COLUMNS = {
    "farmers": {"crops"},
    "staff": {"villages", "domains", "languages"},
    "depots": {"villages_served"},
    "cold_storage": {"suitable_for"},
    "schemes": {"superseded_documents"},
    "chemicals": {"aliases"},
}
BOOL_COLUMNS = {"msp_procurement": {"coop_procures"}}

# Order matters because of foreign keys.
TABLES = [
    "farmers", "staff", "depots", "depot_inventory", "cold_storage", "schemes",
    "chemicals", "dose_limits", "glossary", "mandi_prices", "msp_procurement",
    "orders", "storage_bookings", "loans", "ledger", "insurance_claims",
    "subsidy_applications",
]


def read_csv(name: str) -> list[dict]:
    with open(DATA_DIR / "structured" / f"{name}.csv", newline="", encoding="utf-8") as f:
        return [{k.strip(): (v.strip() if v is not None else "") for k, v in row.items()}
                for row in csv.DictReader(f)]


def read_pack() -> tuple[dict, dict, dict]:
    tables = {name: read_csv(name) for name in TABLES}
    feed = json.loads((DATA_DIR / "feeds" / "prices_latest.json").read_text(encoding="utf-8"))
    weather = {p.stem: json.loads(p.read_text(encoding="utf-8"))
               for p in sorted((DATA_DIR / "feeds" / "weather").glob("*.json"))}
    return tables, feed, weather


def to_db_value(table: str, column: str, value: str):
    if value == "":
        return None
    if column in LIST_COLUMNS.get(table, ()):
        return [v.strip() for v in value.split("|") if v.strip()]
    if column in BOOL_COLUMNS.get(table, ()):
        return value.lower() in ("yes", "true", "1")
    return value


def connect(url: str, attempts: int = 30) -> psycopg.Connection:
    for i in range(attempts):
        try:
            return psycopg.connect(url, autocommit=False)
        except psycopg.OperationalError:
            print(f"waiting for postgres ({i + 1}/{attempts})", flush=True)
            time.sleep(2)
    sys.exit("postgres never came up")


def load_table(cur, table: str, rows: list[dict]) -> None:
    if not rows:
        return
    columns = list(rows[0].keys())
    extra = {}
    if table == "ledger":
        extra["pending"] = lambda r: "pending" in r["description"].lower()
    all_columns = columns + list(extra)
    placeholders = ", ".join(["%s"] * len(all_columns))
    sql = f'INSERT INTO {table} ({", ".join(all_columns)}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
    data = [[to_db_value(table, c, r[c]) for c in columns] + [fn(r) for fn in extra.values()] for r in rows]
    cur.executemany(sql, data)


def flag_rows(cur, issues) -> None:
    for i in issues:
        if not i.flag or not i.row_key:
            continue
        if i.table == "orders":
            cur.execute("UPDATE orders SET quality_flag = %s WHERE order_id = %s", (i.flag, i.row_key))
        elif i.table == "mandi_prices":
            day, mandi, commodity = i.row_key.split("|")
            cur.execute("UPDATE mandi_prices SET quality_flag = %s WHERE date = %s AND mandi = %s AND commodity = %s",
                        (i.flag, day, mandi, commodity))


def main() -> None:
    now = datetime.fromisoformat(os.environ.get("APP_NOW", "2026-12-01T21:30:00+05:30"))
    tables, feed, weather = read_pack()
    issues = run_all(tables, feed, weather, now)

    with connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        cur.execute(sql.SQL("ALTER ROLE kv_app PASSWORD {}").format(
            sql.Literal(os.environ["APP_DB_PASSWORD"])))
        for name in TABLES:
            load_table(cur, name, tables[name])
            print(f"loaded {name}: {len(tables[name])} rows", flush=True)
        cur.executemany(
            "INSERT INTO data_issues (table_name, row_key, problem, handling, severity) VALUES (%s, %s, %s, %s, %s)",
            [(i.table, i.row_key, i.problem, i.handling, i.severity) for i in issues])
        flag_rows(cur, issues)
        conn.commit()

    by_severity = {}
    for i in issues:
        by_severity[i.severity] = by_severity.get(i.severity, 0) + 1
    print(f"data issues found: {len(issues)} {by_severity}", flush=True)
    print("loader done", flush=True)


if __name__ == "__main__":
    main()
