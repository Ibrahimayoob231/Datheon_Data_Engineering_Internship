import json
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import func, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError

from db_loader import init_schema, load_records, make_engine, run_checks
from db_loader import loader
from db_loader.cleaning import clean_records, read_source
from db_loader.db import utcnow
from db_loader.models import Book, LoadRun, PriceHistory

DATA = Path(__file__).resolve().parent.parent / "data"
V1, V2 = DATA / "sample_books_v1.csv", DATA / "sample_books_v2.csv"


@pytest.fixture
def engine(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_schema(eng)
    return eng


def count(engine, model):
    with engine.connect() as c:
        return c.execute(select(func.count()).select_from(model)).scalar_one()


# ------------------------------------------------------------- schema
def test_schema_tables_and_primary_keys(engine):
    insp = inspect(engine)
    assert {"books", "price_history", "load_runs"} <= set(insp.get_table_names())
    for t in ("books", "price_history", "load_runs"):
        assert insp.get_pk_constraint(t)["constrained_columns"] == ["id"]


def test_foreign_keys_are_enforced(engine):
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(insert(PriceHistory).values(book_id=999, price=1.0,
                                                  recorded_at=utcnow(), load_run_id=1))


def test_check_constraints_reject_bad_data(engine):
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(insert(Book).values(url="u", title="t", price=-1, in_stock=True,
                                          price_band="budget", first_seen=utcnow(), last_seen=utcnow()))


# ---------------------------------------------------------- cleaning
def test_read_sources_csv_json_and_task2_db(tmp_path):
    assert len(read_source(str(V1))) == 25
    (tmp_path / "a.json").write_text(json.dumps([{"title": "A", "price": 1, "url": "u"}]))
    assert read_source(str(tmp_path / "a.json"))[0]["title"] == "A"
    db = tmp_path / "task2.db"                      # shape of the Task 2 database
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE books (title, price, rating, in_stock, url)")
        c.execute("INSERT INTO books VALUES ('B', 9.5, 4, 1, 'http://b')")
    rows = read_source(str(db))
    assert rows == [{"title": "B", "price": 9.5, "rating": 4, "in_stock": 1, "url": "http://b"}]
    with pytest.raises(FileNotFoundError):
        read_source(str(tmp_path / "missing.csv"))
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(ValueError):
        read_source(str(tmp_path / "x.txt"))


def test_clean_records_rules():
    rows = [
        {"title": " A  b ", "price": "£10.00", "rating": "9", "in_stock": "True", "url": "u1"},
        {"title": "A", "price": "-3", "url": "u2"},
        {"title": "A", "price": "", "url": "u3"},
        {"title": "", "price": "1", "url": "u4"},
        {"title": "New", "price": "11", "rating": "2", "in_stock": "no", "url": "u1"},
    ]
    clean, rejects, dupes = clean_records(rows)
    assert len(clean) == 1 and clean[0]["title"] == "New" and dupes == 1
    assert [r["reason"] for r in rejects] == ["negative price", "missing price", "missing title"]


# ------------------------------------------------------------- loading
def test_first_load_inserts_and_writes_history(engine):
    stats, rejects = load_records(engine, read_source(str(V1)), batch_size=7)   # several batches
    assert (stats.inserted, stats.updated, stats.unchanged) == (21, 0, 0)
    assert (stats.rejected, stats.duplicates, len(rejects)) == (2, 2, 2)
    assert count(engine, Book) == 21 and count(engine, PriceHistory) == 21


def test_reload_same_file_is_idempotent(engine):
    load_records(engine, read_source(str(V1)))
    stats, _ = load_records(engine, read_source(str(V1)))
    assert (stats.inserted, stats.updated, stats.unchanged) == (0, 0, 21)
    assert count(engine, Book) == 21 and count(engine, PriceHistory) == 21


def test_upsert_updates_changed_rows_and_tracks_price_history(engine):
    load_records(engine, read_source(str(V1)))
    stats, rejects = load_records(engine, read_source(str(V2)))
    assert (stats.inserted, stats.updated, stats.unchanged, len(rejects)) == (2, 4, 8, 1)
    assert stats.history_rows == 5                  # 2 new + 3 price changes (stock change: none)
    assert count(engine, Book) == 23
    with engine.connect() as c:
        b = c.execute(select(Book).where(Book.title == "Soumission")).one()
        assert b.price == 38.5 and b.price_band == "mid"
        assert c.execute(select(func.count()).select_from(PriceHistory)
                         .where(PriceHistory.book_id == b.id)).scalar_one() == 2
        sharp = c.execute(select(Book.in_stock).where(Book.title == "Sharp Objects")).scalar_one()
        assert sharp is False


def test_failed_batch_rolls_back_everything(engine, monkeypatch):
    real = loader._upsert_batch
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(loader, "_upsert_batch", flaky)
    with pytest.raises(RuntimeError):
        load_records(engine, read_source(str(V1)), batch_size=5)
    assert count(engine, Book) == 0 and count(engine, PriceHistory) == 0   # nothing half-loaded
    with engine.connect() as c:
        run = c.execute(select(LoadRun)).one()
    assert run.status == "failed" and "boom" in run.error


def test_invalid_batch_size(engine):
    with pytest.raises(ValueError):
        load_records(engine, [], batch_size=0)


# ---------------------------------------------------------- verification
def test_verify_passes_on_good_database(engine):
    load_records(engine, read_source(str(V1)))
    load_records(engine, read_source(str(V2)))
    results = run_checks(engine)
    assert results and all(r.passed for r in results), [r.name for r in results if not r.passed]


def test_verify_detects_corruption(engine):
    load_records(engine, read_source(str(V1)))
    with engine.begin() as c:
        c.execute(text("DELETE FROM price_history WHERE id = (SELECT MIN(id) FROM price_history)"))
    failed = [r.name for r in run_checks(engine) if not r.passed]
    assert "every book has price history" in failed


def test_verify_flags_empty_database(engine):
    failed = [r.name for r in run_checks(engine) if not r.passed]
    assert "books table is not empty" in failed
