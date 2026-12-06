"""Small reporting helpers for the CLI."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

REPORTS = {
    "Load history": """
        SELECT id AS run, status, rows_read AS read, inserted AS ins, updated AS upd,
               unchanged AS same, rejected AS rej, duplicates AS dupes
        FROM load_runs ORDER BY id""",
    "Books by price band": """
        SELECT price_band, COUNT(*) AS books, ROUND(AVG(price), 2) AS avg_price,
               ROUND(AVG(rating), 2) AS avg_rating
        FROM books GROUP BY price_band
        ORDER BY CASE price_band WHEN 'budget' THEN 1 WHEN 'mid' THEN 2 ELSE 3 END""",
    "Books whose price changed": """
        SELECT b.title, COUNT(ph.id) AS price_points,
               MIN(ph.price) AS lowest, MAX(ph.price) AS highest, b.price AS current
        FROM books b JOIN price_history ph ON ph.book_id = b.id
        GROUP BY b.id, b.title, b.price HAVING COUNT(ph.id) > 1
        ORDER BY MAX(ph.price) - MIN(ph.price) DESC, b.title""",
    "Top 5 best-value (rating 4+, in stock, cheapest)": """
        SELECT title, price, rating FROM books
        WHERE rating >= 4 AND in_stock = TRUE ORDER BY price, title LIMIT 5""",
}


def format_table(headers, rows) -> str:
    cells = [[("" if c is None else str(c)) for c in r] for r in rows]
    widths = [max([len(h)] + [len(r[i]) for r in cells]) for i, h in enumerate(headers)]
    line = lambda vals: " | ".join(v.ljust(w) for v, w in zip(vals, widths))
    return "\n".join([line(headers), "-+-".join("-" * w for w in widths)] + [line(r) for r in cells])


def print_reports(engine: Engine) -> None:
    with engine.connect() as conn:
        for name, sql in REPORTS.items():
            res = conn.execute(text(sql))
            rows = res.fetchall()
            print(f"\n== {name} ==")
            print(format_table(list(res.keys()), rows) if rows else "(no rows)")
