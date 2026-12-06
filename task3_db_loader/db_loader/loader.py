"""Transactional batch upsert loader.

Guarantees
    * ALL-OR-NOTHING: every batch of a run is inside one transaction. If any batch
      fails, the whole run is rolled back and no partial data is left in the tables.
    * IDEMPOTENT: re-loading the same file inserts nothing and changes nothing
      (except `last_seen`).
    * AUDITED: each run is logged in `load_runs` (status running -> success/failed).
    * HISTORY: a price_history row is written for new books and whenever a price changes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterator

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection, Engine

from .cleaning import clean_records
from .db import utcnow
from .models import Book, LoadRun, PriceHistory

log = logging.getLogger("loader")

COMPARE_COLS = ("title", "price", "rating", "in_stock", "price_band")


@dataclass
class LoadStats:
    run_id: int = 0
    rows_read: int = 0
    rejected: int = 0
    duplicates: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    history_rows: int = 0


def _insert_for(dialect: str):
    """Dialect-specific INSERT that supports ON CONFLICT ... DO UPDATE."""
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        raise NotImplementedError(f"Upsert not implemented for '{dialect}'")
    return dialect_insert


def _chunks(items: list, size: int) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _upsert_batch(conn: Connection, batch: list[dict], now, run_id: int, stats: LoadStats) -> None:
    urls = [r["url"] for r in batch]
    existing = {
        row.url: row for row in conn.execute(
            select(Book.id, Book.url, *[getattr(Book, c) for c in COMPARE_COLS])
            .where(Book.url.in_(urls)))
    }

    to_write, unchanged_urls, history_prices = [], [], {}
    for rec in batch:
        old = existing.get(rec["url"])
        if old is None:                                   # brand new book
            stats.inserted += 1
            to_write.append(rec)
            history_prices[rec["url"]] = rec["price"]
        elif any(getattr(old, c) != rec[c] for c in COMPARE_COLS):
            stats.updated += 1
            to_write.append(rec)
            if old.price != rec["price"]:                 # only price changes make history
                history_prices[rec["url"]] = rec["price"]
        else:
            stats.unchanged += 1
            unchanged_urls.append(rec["url"])

    if to_write:                                          # one batched upsert statement
        ins = _insert_for(conn.dialect.name)(Book)
        stmt = ins.on_conflict_do_update(
            index_elements=[Book.url],
            set_={**{c: ins.excluded[c] for c in COMPARE_COLS}, "last_seen": ins.excluded.last_seen})
        conn.execute(stmt, [{**r, "first_seen": now, "last_seen": now} for r in to_write])

    if unchanged_urls:
        conn.execute(update(Book).where(Book.url.in_(unchanged_urls)).values(last_seen=now))

    if history_prices:
        ids = {row.url: row.id for row in conn.execute(
            select(Book.url, Book.id).where(Book.url.in_(list(history_prices))))}
        conn.execute(insert(PriceHistory), [
            {"book_id": ids[u], "price": p, "recorded_at": now, "load_run_id": run_id}
            for u, p in history_prices.items()])
        stats.history_rows += len(history_prices)


def load_records(engine: Engine, raw_records: list[dict], source: str = "<memory>",
                 batch_size: int = 500) -> tuple[LoadStats, list[dict]]:
    """Clean and upsert records. Returns (stats, rejected_rows). Raises on failure."""
    if batch_size < 1 or batch_size > 5000:
        raise ValueError("batch_size must be between 1 and 5000")

    clean, rejects, dupes = clean_records(raw_records)
    stats = LoadStats(rows_read=len(raw_records), rejected=len(rejects), duplicates=dupes)
    now = utcnow()

    # Run record is committed on its own so a failure can still be logged afterwards.
    with engine.begin() as conn:
        stats.run_id = conn.execute(insert(LoadRun).values(
            source=source[:500], started_at=now, status="running",
            rows_read=stats.rows_read, rejected=stats.rejected, duplicates=stats.duplicates,
            inserted=0, updated=0, unchanged=0)).inserted_primary_key[0]

    try:
        with engine.begin() as conn:                      # <-- the single data transaction
            for batch in _chunks(clean, batch_size):
                _upsert_batch(conn, batch, now, stats.run_id, stats)
            conn.execute(update(LoadRun).where(LoadRun.id == stats.run_id).values(
                status="success", finished_at=utcnow(), inserted=stats.inserted,
                updated=stats.updated, unchanged=stats.unchanged))
    except Exception as exc:                              # rolled back automatically
        with engine.begin() as conn:
            conn.execute(update(LoadRun).where(LoadRun.id == stats.run_id).values(
                status="failed", finished_at=utcnow(), error=str(exc)[:1000]))
        log.error("Load failed, transaction rolled back: %s", exc)
        raise
    return stats, rejects
