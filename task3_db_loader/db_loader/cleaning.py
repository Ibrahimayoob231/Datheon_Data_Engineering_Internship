"""Read source files and clean/validate records (same rules as Task 2)."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from pathlib import Path


class RejectRow(Exception):
    """A record failed validation; the message is the reason."""


# ---------------------------------------------------------------- reading
def read_source(path: str) -> list[dict]:
    """Accepts Task 1 output (.csv/.json) or the Task 2 SQLite database (.db)."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Input not found: {p}")
    ext = p.suffix.lower()
    if ext == ".csv":
        with open(p, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    if ext == ".json":
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("JSON input must be a list of records")
        return data
    if ext in (".db", ".sqlite", ".sqlite3"):
        conn = sqlite3.connect(str(p))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT title, price, rating, in_stock, url FROM books").fetchall()
        except sqlite3.Error as exc:
            raise ValueError(f"{p} has no usable 'books' table: {exc}") from exc
        finally:
            conn.close()
        return [dict(r) for r in rows]
    raise ValueError(f"Unsupported input type '{ext}' (use .csv, .json or .db)")


# --------------------------------------------------------------- cleaning
def _text(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _price(v) -> float:
    raw = str(v if v is not None else "")
    if re.match(r"^\s*[^\d.\s]{0,3}\s*-", raw):
        raise RejectRow("negative price")
    digits = re.sub(r"[^\d.]", "", raw)
    if not digits:
        raise RejectRow("missing price")
    try:
        return round(float(digits), 2)
    except ValueError:
        raise RejectRow(f"invalid price: {v!r}")


def _rating(v):
    try:
        r = int(float(v))
    except (TypeError, ValueError):
        return None
    return r if 1 <= r <= 5 else None


def _bool(v) -> bool:
    return str(v).strip().lower() in {"true", "1", "yes", "y", "in stock"}


def price_band(price: float) -> str:
    return "budget" if price < 20 else "mid" if price < 40 else "premium"


def clean_row(raw: dict) -> dict:
    title, url = _text(raw.get("title")), _text(raw.get("url"))
    if not title:
        raise RejectRow("missing title")
    if not url:
        raise RejectRow("missing url")
    price = _price(raw.get("price"))
    return {"title": title, "price": price, "rating": _rating(raw.get("rating")),
            "in_stock": _bool(raw.get("in_stock")), "url": url, "price_band": price_band(price)}


def clean_records(raw_rows: list[dict]) -> tuple[list[dict], list[dict], int]:
    """Return (clean_rows, rejects, duplicates_merged). Latest duplicate wins."""
    clean: dict[str, dict] = {}
    rejects: list[dict] = []
    dupes = 0
    for i, raw in enumerate(raw_rows, start=2):           # row 1 is the header
        try:
            row = clean_row(raw)
        except RejectRow as exc:
            rejects.append({"source_row": i, "reason": str(exc), **raw})
            continue
        if row["url"] in clean:
            dupes += 1
        clean[row["url"]] = row
    return list(clean.values()), rejects, dupes


def write_rejects(rejects: list[dict], path: str) -> None:
    if not rejects:
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for r in rejects for k in r))
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rejects)
