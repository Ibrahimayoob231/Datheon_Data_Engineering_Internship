#!/usr/bin/env python3
"""
ETL pipeline: scraped CSV/JSON  ->  clean & validate  ->  SQLite  ->  SQL reports.

Pipeline stages
    EXTRACT    read records from a .csv or .json file (output of Task 1)
    TRANSFORM  trim text, cast types, validate, derive columns, de-duplicate
    LOAD       create schema, upsert rows into SQLite (safe to re-run)
    REPORT     run analytical SQL queries and print the results

Rows that fail validation are NOT silently dropped: they are written to
rejects.csv together with the reason.

Usage:
    python etl_pipeline.py --input data/sample_books.csv
    python etl_pipeline.py --input ../web-scraper-project/output/books.csv --db output/books.db
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("etl")

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    price       REAL    NOT NULL CHECK (price >= 0),
    rating      INTEGER CHECK (rating BETWEEN 1 AND 5),
    in_stock    INTEGER NOT NULL CHECK (in_stock IN (0, 1)),
    url         TEXT    NOT NULL UNIQUE,
    price_band  TEXT    NOT NULL,
    loaded_at   TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_books_rating ON books(rating);
CREATE INDEX IF NOT EXISTS idx_books_band   ON books(price_band);

CREATE TABLE IF NOT EXISTS etl_runs (
    run_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at     TEXT    NOT NULL,
    source     TEXT    NOT NULL,
    extracted  INTEGER NOT NULL,
    rejected   INTEGER NOT NULL,
    duplicates INTEGER NOT NULL,
    loaded     INTEGER NOT NULL
);
"""

UPSERT = """
INSERT INTO books (title, price, rating, in_stock, url, price_band, loaded_at)
VALUES (:title, :price, :rating, :in_stock, :url, :price_band, :loaded_at)
ON CONFLICT(url) DO UPDATE SET
    title=excluded.title, price=excluded.price, rating=excluded.rating,
    in_stock=excluded.in_stock, price_band=excluded.price_band,
    loaded_at=excluded.loaded_at;
"""

# name -> SQL. Also stored in queries.sql for reference.
REPORTS = {
    "Overview": """
        SELECT COUNT(*) AS books, ROUND(AVG(price), 2) AS avg_price,
               MIN(price) AS min_price, MAX(price) AS max_price
        FROM books""",
    "Average price & count per rating": """
        SELECT COALESCE(CAST(rating AS TEXT), 'unrated') AS rating,
               COUNT(*) AS books, ROUND(AVG(price), 2) AS avg_price
        FROM books GROUP BY rating ORDER BY rating DESC""",
    "Stock availability": """
        SELECT CASE in_stock WHEN 1 THEN 'in stock' ELSE 'out of stock' END AS status,
               COUNT(*) AS books,
               ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM books), 1) AS pct
        FROM books GROUP BY in_stock""",
    "Price band distribution": """
        SELECT price_band, COUNT(*) AS books, ROUND(AVG(rating), 2) AS avg_rating
        FROM books GROUP BY price_band
        ORDER BY CASE price_band WHEN 'budget' THEN 1 WHEN 'mid' THEN 2 ELSE 3 END""",
    "Top 5 most expensive": """
        SELECT title, price, rating FROM books ORDER BY price DESC, title LIMIT 5""",
    "Best value: rated 4+ and cheapest (in stock)": """
        SELECT title, price, rating FROM books
        WHERE rating >= 4 AND in_stock = 1 ORDER BY price, title LIMIT 5""",
}


# ---------------------------------------------------------------- EXTRACT
def extract(path: str) -> list[dict]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Input file not found: {p}")
    if p.suffix.lower() == ".json":
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("JSON input must be a list of records")
        return data
    if p.suffix.lower() == ".csv":
        with open(p, newline="", encoding="utf-8-sig") as f:   # -sig strips Excel BOM
            return list(csv.DictReader(f))
    raise ValueError(f"Unsupported file type: {p.suffix} (use .csv or .json)")


# -------------------------------------------------------------- TRANSFORM
class RejectRow(Exception):
    """Raised when a record fails validation; message is the reason."""


def _clean_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _to_price(value) -> float:
    raw = str(value or "")
    if re.match(r"^\s*[^\d.\s]{0,3}\s*-", raw):          # "-5", "£-5", "$ -5"
        raise RejectRow("negative price")
    text = re.sub(r"[^\d.]", "", raw)                   # drops £ $ , spaces
    if not text:
        raise RejectRow("missing price")
    try:
        price = float(text)
    except ValueError:
        raise RejectRow(f"invalid price: {value!r}")
    if price < 0:
        raise RejectRow("negative price")
    return round(price, 2)


def _to_rating(value) -> int | None:
    try:
        r = int(float(value))
    except (TypeError, ValueError):
        return None
    return r if 1 <= r <= 5 else None


def _to_bool(value) -> int:
    return 1 if str(value).strip().lower() in {"true", "1", "yes", "y", "in stock"} else 0


def price_band(price: float) -> str:
    return "budget" if price < 20 else "mid" if price < 40 else "premium"


def transform_row(raw: dict, loaded_at: str) -> dict:
    title = _clean_text(raw.get("title"))
    url = _clean_text(raw.get("url"))
    if not title:
        raise RejectRow("missing title")
    if not url:
        raise RejectRow("missing url")
    price = _to_price(raw.get("price"))
    return {
        "title": title,
        "price": price,
        "rating": _to_rating(raw.get("rating")),
        "in_stock": _to_bool(raw.get("in_stock")),
        "url": url,
        "price_band": price_band(price),
        "loaded_at": loaded_at,
    }


def transform(raw_rows: list[dict]) -> tuple[list[dict], list[dict], int]:
    """Return (clean_rows, rejects, duplicate_count)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    clean: dict[str, dict] = {}
    rejects: list[dict] = []
    duplicates = 0
    for i, raw in enumerate(raw_rows, start=2):          # row 1 = header
        try:
            row = transform_row(raw, now)
        except RejectRow as exc:
            rejects.append({"source_row": i, "reason": str(exc), **raw})
            continue
        if row["url"] in clean:
            duplicates += 1                              # keep the latest occurrence
        clean[row["url"]] = row
    return list(clean.values()), rejects, duplicates


# ------------------------------------------------------------------- LOAD
def load(rows: list[dict], db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    with conn:                                           # one atomic transaction
        conn.executemany(UPSERT, rows)
    return conn


def log_run(conn, source, extracted, rejected, duplicates, loaded) -> None:
    with conn:
        conn.execute(
            "INSERT INTO etl_runs (run_at, source, extracted, rejected, duplicates, loaded) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"),
             source, extracted, rejected, duplicates, loaded))


def write_rejects(rejects: list[dict], path: str) -> None:
    if not rejects:
        return
    fields = list(dict.fromkeys(k for r in rejects for k in r))
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rejects)


# ----------------------------------------------------------------- REPORT
def run_report(conn: sqlite3.Connection, sql: str) -> tuple[list[str], list[tuple]]:
    cur = conn.execute(sql)
    return [d[0] for d in cur.description], cur.fetchall()


def format_table(headers: list[str], rows: list[tuple]) -> str:
    cells = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) if cells else len(h)
              for i, h in enumerate(headers)]
    line = lambda vals: " | ".join(v.ljust(w) for v, w in zip(vals, widths))
    out = [line(headers), "-+-".join("-" * w for w in widths)]
    out += [line(r) for r in cells]
    return "\n".join(out)


def print_reports(conn: sqlite3.Connection) -> None:
    for name, sql in REPORTS.items():
        headers, rows = run_report(conn, sql)
        print(f"\n== {name} ==")
        print(format_table(headers, rows))


# -------------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description="ETL: CSV/JSON -> SQLite -> SQL reports")
    ap.add_argument("--input", required=True, help="path to .csv or .json from Task 1")
    ap.add_argument("--db", default="output/books.db", help="SQLite file (default output/books.db)")
    ap.add_argument("--rejects", default="output/rejects.csv", help="where to write invalid rows")
    ap.add_argument("--no-report", action="store_true", help="skip the SQL reports")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                        datefmt="%H:%M:%S")
    try:
        raw = extract(args.input)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        log.error("Extract failed: %s", exc)
        return 1
    log.info("EXTRACT   %d records from %s", len(raw), args.input)

    clean, rejects, dupes = transform(raw)
    log.info("TRANSFORM %d clean, %d rejected, %d duplicates merged", len(clean), len(rejects), dupes)
    if rejects:
        write_rejects(rejects, args.rejects)
        log.warning("Rejected rows written to %s", args.rejects)

    conn = load(clean, args.db)
    log_run(conn, args.input, len(raw), len(rejects), dupes, len(clean))
    total = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    log.info("LOAD      %d rows upserted; table now holds %d rows (%s)", len(clean), total, args.db)

    if not args.no_report:
        print_reports(conn)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
