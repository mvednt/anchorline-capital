#!/usr/bin/env python3
"""Apply the schema to a Postgres, each migration exactly once.

    ./scripts/bootstrap_db.py              # apply whatever is missing
    ./scripts/bootstrap_db.py --dry-run    # say what would be applied
    ./scripts/bootstrap_db.py --adopt      # record them as applied, run none

Until now the only way to build the schema was devdb.sh, which replays every
file in db/migrations and therefore works exactly once -- the second run dies
on `CREATE TABLE decisions`. That was survivable while the only database was a
local one that could be thrown away. It is not survivable for a managed
Postgres that the pilot depends on, where the question "has 003 been applied
here?" has to have an answer.

So the database keeps a ledger of what it has had applied. --adopt is for the
one database that predates the ledger: it records the files as applied without
running them, which is right only when the schema is already there.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import psycopg
from psycopg.rows import dict_row

from anchorline.config import get_settings

MIGRATIONS = pathlib.Path(__file__).resolve().parent.parent / "db" / "migrations"

LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename   TEXT        PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--adopt", action="store_true",
                    help="record every migration as applied without running it")
    ap.add_argument("--dsn", help="override DATABASE_URL")
    args = ap.parse_args()

    dsn = args.dsn or get_settings().database_url
    if not dsn:
        print("DATABASE_URL is not set, and no --dsn was given.")
        return 2

    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        print(f"no migrations found in {MIGRATIONS}")
        return 1

    # Show where we are pointed, without the password.
    shown = dsn.split("@")[-1] if "@" in dsn else dsn
    print(f"database  {shown}")

    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute(LEDGER)
        conn.commit()

        done = {
            r["filename"]
            for r in conn.execute("SELECT filename FROM schema_migrations").fetchall()
        }
        pending = [f for f in files if f.name not in done]

        print(f"migrations {len(files)} on disk, {len(done)} already applied, "
              f"{len(pending)} pending")

        if not pending:
            print("\nnothing to do; the schema is up to date")
            return 0

        for f in pending:
            print(f"  pending  {f.name}")

        if args.dry_run:
            print("\n(dry run — nothing applied)")
            return 0

        for f in pending:
            if args.adopt:
                conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s) "
                    "ON CONFLICT DO NOTHING", (f.name,)
                )
                conn.commit()
                print(f"  adopted  {f.name} (not run)")
                continue

            # One transaction per migration: a failure leaves the ones before
            # it applied and recorded, and this one neither.
            try:
                conn.execute(f.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)", (f.name,)
                )
                conn.commit()
                print(f"  applied  {f.name}")
            except Exception as e:                              # noqa: BLE001
                conn.rollback()
                print(f"\n{f.name} failed and was rolled back:\n  {e}")
                return 1

        tables = conn.execute(
            "SELECT count(*) AS n FROM information_schema.tables "
            " WHERE table_schema = 'public'"
        ).fetchone()["n"]
        print(f"\nschema is up to date: {tables} tables in public")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
