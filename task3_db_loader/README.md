# Task 3 – Database Loader: SQLAlchemy, Upserts & Query Verification

**Internship – Datheon Data Engineering** | Name: _<your name>_ | Date: _<date>_

A database loader module that connects to **SQLite or PostgreSQL**, creates the
schema, and performs **transaction-safe batch upserts**. It completes the pipeline
built in the earlier tasks:

```
Task 1: scrape ──► books.csv/json ─┐
                                   ├──► Task 3 loader ──► SQL database ──► verify / report
Task 2: ETL ─────► books.db ───────┘      (clean → upsert in one transaction)
```

## Features
| Requirement | How it is done |
|---|---|
| Connect to SQLite **or** PostgreSQL | `make_engine(url)`; only the URL changes |
| Create schema | SQLAlchemy models, `create_all()` (safe to run repeatedly) |
| Primary keys | Every table has an integer `id` PK; `books.url` is a UNIQUE natural key |
| Upsert (insert or update on conflict) | `INSERT … ON CONFLICT(url) DO UPDATE`, using the SQLite/PostgreSQL dialect inserts |
| Batch inserts | Records processed in configurable batches (`--batch-size`, default 500) with executemany |
| Transaction safety | One transaction per run: any failure **rolls back everything**; the failure is logged in `load_runs` |
| Query verification scripts | 21 checks (`verify`) plus the same SQL exported to `sql/verification_queries.sql` |

## Database schema
```
load_runs (id PK, source, started_at, finished_at, status, rows_read, rejected,
           duplicates, inserted, updated, unchanged, error)
     ▲
     │ FK load_run_id
price_history (id PK, book_id FK→books.id ON DELETE CASCADE, price, recorded_at, load_run_id)
     │
     ▼ FK book_id
books (id PK, url UNIQUE, title, price, rating, in_stock, price_band, first_seen, last_seen)
```
Constraints in the database: `price >= 0`, `rating` NULL or 1–5, `price_band` in
(budget, mid, premium), `status` in (running, success, failed). Foreign keys are
switched on for SQLite (`PRAGMA foreign_keys=ON`) because SQLite ignores them by default.

## Project structure
```
task3_db_loader/
├── main.py                       # CLI: load | verify | report | export-sql
├── db_loader/
│   ├── models.py                 # tables, keys, constraints
│   ├── db.py                     # engine creation, schema init
│   ├── cleaning.py               # read csv/json/.db + validate/clean (same rules as Task 2)
│   ├── loader.py                 # batch upsert + transaction logic
│   ├── verify.py                 # verification checks
│   └── report.py                 # analytics queries
├── sql/verification_queries.sql  # the checks as plain SQL
├── data/sample_books_v1.csv      # sample (dirty) data
├── data/sample_books_v2.csv      # changed prices + new books, to demonstrate upserts
├── tests/test_loader.py          # 13 tests
├── .vscode/launch.json           # F5 run configurations
└── output/                       # library.db is created here
```

## Setup (VS Code)
```bash
python -m venv .venv
.venv\Scripts\Activate.ps1          # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
```
Then in VS Code: `Ctrl+Shift+P` → **Python: Select Interpreter** → choose `.venv`.

## Usage
```bash
# 1. Load Task 1 output (use your real scraped file)
python main.py load --input ../task1_web_scraper/output/books.csv

#    ...or migrate the Task 2 database
python main.py load --input ../task2_etl_sqlite/output/books.db

# 2. Verify the database (exit code 1 if any check fails)
python main.py verify

# 3. Reports
python main.py report

# Demo of upsert behaviour with the included samples
python main.py load --input data/sample_books_v1.csv   # inserts
python main.py load --input data/sample_books_v1.csv   # inserts 0, unchanged all
python main.py load --input data/sample_books_v2.csv   # inserts 2, updates 4, unchanged 8

# Use PostgreSQL instead of SQLite (pip install psycopg2-binary first)
python main.py load --input data/sample_books_v1.csv --db postgresql+psycopg2://user:password@localhost:5432/mydb
```
You can also set `DATABASE_URL` instead of passing `--db`. Run the tests with `pytest -q`.

## Sample run
```
LOAD COMPLETE  (run #3, database: sqlite:///output/library.db)
  read 15 | rejected 1 | duplicates merged 0
  inserted 2 | updated 4 | unchanged 8 | price_history +5

21/21 checks passed
```
_Replace this with a run on your own scraped data and add a screenshot._

## How the loader works
1. **Clean** – same validation as Task 2 (bad rows rejected with a reason, duplicates merged).
2. **Log** – a `load_runs` row (`running`) is committed on its own.
3. **Upsert in one transaction** – for each batch: look up existing rows by URL,
   classify them as new / changed / unchanged, upsert new and changed rows in a single
   statement, touch `last_seen` for unchanged rows, and add `price_history` rows for
   new books and price changes.
4. **Commit or roll back** – if every batch succeeds, the run is marked `success`
   in the same transaction. If anything fails, all changes roll back and the run is
   marked `failed` with the error message.

## Verification checks (summary)
Structure: tables exist, primary keys, UNIQUE `books.url`, both foreign keys.
Data quality (each counts violations, expected 0): table not empty, no duplicate URLs,
no blank titles, no negative prices, valid ratings, price band consistent with price,
`first_seen <= last_seen`, no orphan history rows, every book has history, latest history
price equals current price, run counts reconcile, no run stuck in "running".

## Design decisions
- **Natural-key upsert on `url`** makes the loader safe to re-run after every scrape.
- **Compare before write** gives exact inserted/updated/unchanged counts and avoids
  writing history rows when nothing changed.
- **Dialect-specific `ON CONFLICT`** keeps the upsert atomic in a single statement
  on both SQLite and PostgreSQL.
- Prices use `Float` for simplicity. For real financial data, use `Numeric(10, 2)`
  on PostgreSQL.

## Limitations / future work
- PostgreSQL support uses the same SQLAlchemy code path, but the automated tests run
  on SQLite only.
- Could add Alembic migrations, a connection-pool config, or bulk `COPY` for very large loads.
- Could schedule scraper → ETL → loader with cron or Airflow.

## What I learned
_Write 3–4 sentences in your own words (upserts, transactions/rollback, foreign keys, verification)._
