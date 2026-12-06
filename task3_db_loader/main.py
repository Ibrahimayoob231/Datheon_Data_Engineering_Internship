#!/usr/bin/env python3
"""Command line interface.

    python main.py load   --input data/sample_books_v1.csv
    python main.py verify
    python main.py report
    python main.py export-sql

Database: --db URL, or DATABASE_URL env var, default sqlite:///output/library.db
PostgreSQL URL: postgresql+psycopg2://user:password@localhost:5432/dbname
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from sqlalchemy.exc import SQLAlchemyError

from db_loader import init_schema, load_records, make_engine, run_checks
from db_loader.cleaning import read_source, write_rejects
from db_loader.db import safe_url
from db_loader.report import print_reports
from db_loader.verify import export_sql

log = logging.getLogger("main")


def cmd_load(args) -> int:
    try:
        raw = read_source(args.input)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        log.error("Cannot read input: %s", exc)
        return 1
    engine = make_engine(args.db)
    try:
        init_schema(engine)
        stats, rejects = load_records(engine, raw, source=args.input, batch_size=args.batch_size)
    except (SQLAlchemyError, ValueError) as exc:
        log.error("Load FAILED and was rolled back: %s", exc)
        return 1
    if rejects:
        write_rejects(rejects, args.rejects)
    print(f"\nLOAD COMPLETE  (run #{stats.run_id}, database: {safe_url(engine)})")
    print(f"  read {stats.rows_read} | rejected {stats.rejected} | duplicates merged {stats.duplicates}")
    print(f"  inserted {stats.inserted} | updated {stats.updated} | unchanged {stats.unchanged}"
          f" | price_history +{stats.history_rows}")
    if rejects:
        print(f"  rejected rows saved to {args.rejects}")
    return 0


def cmd_verify(args) -> int:
    engine = make_engine(args.db)
    results = run_checks(engine)
    print(f"Verifying {safe_url(engine)}\n")
    for r in results:
        print(f"  [{'PASS' if r.passed else 'FAIL'}] {r.name}" + (f"  -> {r.detail}" if r.detail and not r.passed else ""))
    failed = [r for r in results if not r.passed]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def cmd_report(args) -> int:
    print_reports(make_engine(args.db))
    return 0


def cmd_export_sql(args) -> int:
    export_sql(args.path)
    print(f"Wrote {args.path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLAlchemy database loader")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_db(p):
        p.add_argument("--db", help="SQLAlchemy URL (default: $DATABASE_URL or sqlite:///output/library.db)")

    p = sub.add_parser("load", help="clean and upsert records into the database")
    p.add_argument("--input", required=True, help=".csv/.json from Task 1 or .db from Task 2")
    p.add_argument("--batch-size", type=int, default=500)
    p.add_argument("--rejects", default="output/rejects.csv")
    add_db(p)
    p.set_defaults(func=cmd_load)

    p = sub.add_parser("verify", help="run structural and data-quality checks")
    add_db(p)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("report", help="print load history and analytics")
    add_db(p)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("export-sql", help="write the verification queries to a .sql file")
    p.add_argument("--path", default="sql/verification_queries.sql")
    p.set_defaults(func=cmd_export_sql)

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
