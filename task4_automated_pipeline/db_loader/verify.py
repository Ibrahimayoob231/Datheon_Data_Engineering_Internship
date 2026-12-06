"""Query verification: structural checks + data-quality SQL checks.

Every SQL check counts VIOLATIONS, so 0 means pass. The same SQL is exported to
sql/verification_queries.sql so it can be run by hand in any SQL client.
"""
from __future__ import annotations

import textwrap
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

REQUIRED_TABLES = {"books": ["id"], "price_history": ["id"], "load_runs": ["id"]}

# name -> SQL returning one number = count of violations (expected 0)
SQL_CHECKS: dict[str, str] = {
    "books table is not empty":
        "SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END FROM books",
    "no duplicate URLs":
        "SELECT COUNT(*) FROM (SELECT url FROM books GROUP BY url HAVING COUNT(*) > 1) d",
    "no blank titles":
        "SELECT COUNT(*) FROM books WHERE title IS NULL OR TRIM(title) = ''",
    "no negative prices":
        "SELECT COUNT(*) FROM books WHERE price < 0",
    "ratings are NULL or 1-5":
        "SELECT COUNT(*) FROM books WHERE rating IS NOT NULL AND rating NOT BETWEEN 1 AND 5",
    "price_band matches price":
        """SELECT COUNT(*) FROM books WHERE
               (price < 20 AND price_band <> 'budget')
            OR (price >= 20 AND price < 40 AND price_band <> 'mid')
            OR (price >= 40 AND price_band <> 'premium')""",
    "first_seen <= last_seen":
        "SELECT COUNT(*) FROM books WHERE first_seen > last_seen",
    "no orphan price_history rows (FK integrity)":
        """SELECT COUNT(*) FROM price_history ph
           LEFT JOIN books b ON b.id = ph.book_id WHERE b.id IS NULL""",
    "every book has price history":
        """SELECT COUNT(*) FROM books b
           WHERE NOT EXISTS (SELECT 1 FROM price_history ph WHERE ph.book_id = b.id)""",
    "latest history price equals current price":
        """SELECT COUNT(*) FROM books b WHERE b.price <> (
               SELECT ph.price FROM price_history ph WHERE ph.book_id = b.id
               ORDER BY ph.recorded_at DESC, ph.id DESC LIMIT 1)""",
    "successful runs reconcile (read = ins+upd+unch+rejected+dupes)":
        """SELECT COUNT(*) FROM load_runs WHERE status = 'success'
           AND rows_read <> inserted + updated + unchanged + rejected + duplicates""",
    "no runs stuck in 'running'":
        "SELECT COUNT(*) FROM load_runs WHERE status = 'running'",
}


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""


def _structure_checks(engine: Engine) -> list[CheckResult]:
    insp = inspect(engine)
    results = []
    tables = set(insp.get_table_names())
    for table, pk_cols in REQUIRED_TABLES.items():
        if table not in tables:
            results.append(CheckResult(f"table '{table}' exists", False, "missing"))
            continue
        results.append(CheckResult(f"table '{table}' exists", True))
        pk = insp.get_pk_constraint(table).get("constrained_columns", [])
        results.append(CheckResult(f"'{table}' primary key = {pk_cols}", pk == pk_cols, f"found {pk}"))

    if "books" in tables:
        uniq = [c["column_names"] for c in insp.get_unique_constraints("books")]
        uniq += [i["column_names"] for i in insp.get_indexes("books") if i.get("unique")]
        results.append(CheckResult("'books.url' has a UNIQUE constraint", ["url"] in uniq))
    if "price_history" in tables:
        fks = {(tuple(f["constrained_columns"]), f["referred_table"])
               for f in insp.get_foreign_keys("price_history")}
        results.append(CheckResult("'price_history.book_id' -> books FK",
                                   (("book_id",), "books") in fks))
        results.append(CheckResult("'price_history.load_run_id' -> load_runs FK",
                                   (("load_run_id",), "load_runs") in fks))
    return results


def run_checks(engine: Engine) -> list[CheckResult]:
    results = _structure_checks(engine)
    if not all(r.passed for r in results if "exists" in r.name):
        return results                                     # can't query missing tables
    with engine.connect() as conn:
        for name, sql in SQL_CHECKS.items():
            try:
                bad = conn.execute(text(sql)).scalar_one()
                results.append(CheckResult(name, bad == 0, f"{bad} violation(s)" if bad else ""))
            except Exception as exc:                       # a broken query counts as a failure
                results.append(CheckResult(name, False, f"query error: {exc}"))
    return results


def export_sql(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("-- Verification queries: each returns the number of violations (expected: 0)\n")
        for name, sql in SQL_CHECKS.items():
            f.write(f"\n-- {name}\n{textwrap.dedent(sql).strip()};\n")
