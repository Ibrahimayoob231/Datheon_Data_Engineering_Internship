import csv, json, os, sqlite3, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import etl_pipeline as etl

NOW = "2026-01-01T00:00:00+00:00"
GOOD = {"title": "  Hello   World ", "price": "£12.50", "rating": "4", "in_stock": "True", "url": "http://x/1"}


def test_transform_row_cleans_and_derives():
    r = etl.transform_row(GOOD, NOW)
    assert r["title"] == "Hello World"
    assert r["price"] == 12.5 and r["price_band"] == "budget"
    assert r["rating"] == 4 and r["in_stock"] == 1


@pytest.mark.parametrize("price,band", [(19.99, "budget"), (20, "mid"), (39.99, "mid"), (40, "premium")])
def test_price_bands(price, band):
    assert etl.price_band(price) == band


@pytest.mark.parametrize("bad,reason", [
    ({**GOOD, "price": ""}, "missing price"),
    ({**GOOD, "title": " "}, "missing title"),
    ({**GOOD, "url": ""}, "missing url"),
    ({**GOOD, "price": "-5"}, "negative"),
])
def test_rejects(bad, reason):
    with pytest.raises(etl.RejectRow, match=reason):
        etl.transform_row(bad, NOW)


def test_bad_rating_becomes_null_not_reject():
    assert etl.transform_row({**GOOD, "rating": "banana"}, NOW)["rating"] is None
    assert etl.transform_row({**GOOD, "rating": "9"}, NOW)["rating"] is None


def test_transform_dedupes_and_reports_rejects():
    rows = [GOOD, {**GOOD, "title": "Newer"}, {**GOOD, "url": "http://x/2", "price": ""}]
    clean, rejects, dupes = etl.transform(rows)
    assert len(clean) == 1 and clean[0]["title"] == "Newer"   # latest wins
    assert dupes == 1 and len(rejects) == 1 and rejects[0]["source_row"] == 4


def test_extract_csv_and_json(tmp_path):
    (tmp_path / "a.csv").write_text("title,price\nA,1\n", encoding="utf-8-sig")
    (tmp_path / "a.json").write_text(json.dumps([{"title": "A", "price": 1}]))
    assert etl.extract(str(tmp_path / "a.csv")) == [{"title": "A", "price": "1"}]
    assert etl.extract(str(tmp_path / "a.json"))[0]["title"] == "A"
    with pytest.raises(FileNotFoundError):
        etl.extract(str(tmp_path / "nope.csv"))
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(ValueError):
        etl.extract(str(tmp_path / "a.txt"))


def test_load_is_idempotent_upsert(tmp_path):
    db = str(tmp_path / "t.db")
    clean, _, _ = etl.transform([GOOD])
    etl.load(clean, db).close()
    clean2, _, _ = etl.transform([{**GOOD, "price": "99"}])
    conn = etl.load(clean2, db)                                # same url again
    rows = conn.execute("SELECT COUNT(*), MAX(price) FROM books").fetchone()
    assert rows == (1, 99.0)


def test_schema_constraints_enforced(tmp_path):
    conn = etl.load([], str(tmp_path / "t.db"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO books(title,price,rating,in_stock,url,price_band,loaded_at) "
                     "VALUES ('x',-1,3,1,'u','budget','now')")


def test_end_to_end_on_sample_data(tmp_path):
    sample = os.path.join(os.path.dirname(__file__), "..", "data", "sample_books.csv")
    raw = etl.extract(sample)
    clean, rejects, dupes = etl.transform(raw)
    assert (len(raw), len(clean), len(rejects), dupes) == (25, 21, 2, 2)
    conn = etl.load(clean, str(tmp_path / "t.db"))
    for name, sql in etl.REPORTS.items():                      # every report must run
        headers, rows = etl.run_report(conn, sql)
        assert headers and rows, name
    etl.write_rejects(rejects, str(tmp_path / "r.csv"))
    assert len(list(csv.DictReader(open(tmp_path / "r.csv", encoding="utf-8-sig")))) == 2
