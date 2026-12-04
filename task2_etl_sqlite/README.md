# Task 2 – ETL Pipeline: CSV/JSON → Clean → SQLite → SQL Reports

**Internship – Datheon Data Engineering** | Name: _<your name>_ | Date: _<date>_

Takes the records scraped in **Task 1** (`books.csv` / `books.json`), validates
and cleans them, loads them into a **SQLite** database, and runs analytical SQL
queries on the result.

```
 Task 1 scraper ──► books.csv ──► EXTRACT ──► TRANSFORM ──► LOAD ──► SQLite ──► SQL reports
                                                  │
                                                  └──► output/rejects.csv  (invalid rows + reason)
```

## Project structure
```
task2_etl_sqlite/
├── etl_pipeline.py        # extract / transform / load / report + CLI
├── queries.sql            # the SQL reports, runnable in any SQLite client
├── data/sample_books.csv  # small dirty sample (duplicates, bad rows) for testing
├── tests/test_etl.py      # 15 offline tests
├── output/                # books.db and rejects.csv are created here
└── requirements.txt       # only pytest; the pipeline uses the standard library
```

## Setup & run
```bash
python -m venv .venv
.venv\Scripts\activate            # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 1) try it on the included sample
python etl_pipeline.py --input data/sample_books.csv

# 2) run it on your real Task 1 output
python etl_pipeline.py --input ../task1_web_scraper/output/books.csv

# 3) tests
pytest -q
```
Options: `--db PATH` (default `output/books.db`), `--rejects PATH`, `--no-report`.

## What each stage does
| Stage | Work done |
|---|---|
| **Extract** | Reads `.csv` (handles Excel BOM) or `.json`; clear errors for a missing or unsupported file |
| **Transform** | Trims and collapses whitespace; strips `£ $ ,` from prices; converts types; validates; derives `price_band` (budget < 20 ≤ mid < 40 ≤ premium); de-duplicates by URL (latest wins) |
| **Load** | Creates schema with constraints and indexes; **upserts** on `url` in one transaction, so re-running never creates duplicates |
| **Report** | Runs 6 SQL queries and prints formatted tables |

### Data-quality rules
| Problem | Action |
|---|---|
| Missing/invalid/negative price, missing title or URL | **Rejected**, written to `rejects.csv` with a reason and the source row number |
| Rating missing or outside 1–5 | Kept, rating stored as `NULL` (shown as "unrated") |
| Same URL appears more than once | Merged into one row; counted in the run log |

### Database schema
`books(id, title, price, rating, in_stock, url UNIQUE, price_band, loaded_at)` with
`CHECK` constraints on price, rating and in_stock, plus `etl_runs` which logs every run
(rows extracted / rejected / duplicates / loaded) as an audit trail.

## Sample output (from `data/sample_books.csv`)
```
EXTRACT   25 records
TRANSFORM 21 clean, 2 rejected, 2 duplicates merged
LOAD      21 rows upserted; table now holds 21 rows

== Stock availability ==
status       | books | pct
-------------+-------+-----
out of stock | 3     | 14.3
in stock     | 18    | 85.7
```
_Replace with your own run on the real Task 1 data and add a screenshot._

## Design decisions
- **Standard library only** (`csv`, `sqlite3`) so there is nothing extra to install.
- **Idempotent load** via `ON CONFLICT(url) DO UPDATE`: safe to re-run after every scrape.
- **Rejects are kept, not hidden**, so data loss is visible and auditable.
- **Constraints in the database** act as a second safety net behind the Python validation.

## Limitations / future work
- Specific to the books schema; a generic version could read a column-mapping config.
- Possible extensions: pandas for larger files, PostgreSQL instead of SQLite,
  a scheduler (cron) to run scraper → ETL daily, price-history tracking.

## What I learned
_Write 3–4 sentences in your own words (ETL stages, why upsert matters, data validation)._
