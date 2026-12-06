# Task 4 – Automated ETL Pipeline: Schedule, Log & Email Summary

**Internship – Datheon Data Engineering** | Name: _<your name>_ | Date: _<date>_

An autonomous pipeline that **scrapes → cleans → loads → verifies → emails a summary**
on a timer, with persistent logs. It combines the work from the earlier tasks:

```
 Timer (schedule / cron / Task Scheduler)
        │
        ▼
 ┌─────────────┐   ┌────────────────────┐   ┌──────────┐   ┌────────┐   ┌─────────────┐
 │ EXTRACT     │──►│ TRANSFORM + LOAD   │──►│ VERIFY   │──►│ REPORT │──►│ NOTIFY      │
 │ Task 1      │   │ Tasks 2 + 3        │   │ Task 3   │   │ stats  │   │ email /     │
 │ scraper     │   │ clean, upsert,     │   │ 21 SQL   │   │ price  │   │ webhook     │
 └─────────────┘   │ price history      │   │ checks   │   │ changes│   └─────────────┘
                   └────────────────────┘   └──────────┘   └────────┘
        every stage is timed and logged to  logs/pipeline.log (rotating)
```

## Requirement checklist
| Requirement | Implementation |
|---|---|
| Combine extract, transform, load | `pipeline/runner.py` orchestrates the Task 1 scraper and the Task 3 loader |
| Scheduled via schedule / cron | Python `schedule` library (`main.py schedule`) **and** cron / Windows Task Scheduler (`main.py run`, see `cron.example`) |
| `logging` module trace logs | Rotating file `logs/pipeline.log` (1 MB × 5 backups) + console, every stage timed |
| Email a summary on completion | `smtplib` (STARTTLS/SSL) with text + HTML body and the run log attached; optional Slack/Discord/Teams webhook |
| Persist logs | `logs/pipeline.log`, `output/run_history.jsonl`, raw JSON snapshots in `data/raw/` |
| Failure handling | A failed run sends a **FAILED** email with the error and last log lines; exit code 1 for cron |

## Project structure
```
task4_automated_pipeline/
├── main.py                 # CLI: run | schedule | test-notify | history
├── config.json             # site selectors, DB URL, schedule, email settings
├── .env.example            # copy to .env and add SMTP credentials (never commit .env)
├── cron.example            # cron + Windows Task Scheduler commands
├── pipeline/
│   ├── runner.py           # orchestration, stages, summary, run history
│   ├── scheduler.py        # `schedule` library setup + loop
│   ├── notify.py           # email (smtplib) + webhook
│   ├── logging_setup.py    # rotating log + per-run capture
│   ├── lock.py             # lock file: no overlapping runs
│   ├── config.py           # settings loader
│   └── scraper.py          # Task 1 scraper (copied so this folder is self-contained)
├── db_loader/              # Task 3 loader (copied): models, upserts, verification
├── tests/test_pipeline.py  # 13 offline tests
├── logs/  output/  data/raw/
└── requirements.txt
```

## Setup (VS Code, Windows)
1. Open the `task4_automated_pipeline` folder in VS Code (**File → Open Folder**).
2. Terminal (`` Ctrl+` ``):
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   python -m pip install --default-timeout=100 -r requirements.txt
   ```
3. `Ctrl+Shift+P` → **Python: Select Interpreter** → pick the `.venv` one.
4. Run the tests: `python -m pytest -q` → `13 passed`.

## Usage
```powershell
python main.py run                                   # run once now
python main.py schedule                              # run on the timer from config.json (daily 09:00)
python main.py schedule --every-minutes 1 --run-now  # quick demo: runs now, then every minute
python main.py history                               # table of past runs
python main.py test-notify                           # send a test email/webhook
```
In VS Code you can also press **F5** and choose a ready-made configuration.

### Schedule options (`config.json → schedule`)
| mode | example |
|---|---|
| `every_minutes` | `{"mode": "every_minutes", "every_minutes": 30}` |
| `hourly` | `{"mode": "hourly"}` |
| `daily` | `{"mode": "daily", "at": "09:00"}` |
| `weekly` | `{"mode": "weekly", "day": "monday", "at": "09:00"}` |

Times use the computer's local clock. `main.py schedule` only runs while the terminal stays open.

### Running unattended: cron / Task Scheduler
Use these when the pipeline should run even if no terminal is open (full commands in `cron.example`):
- **Linux/macOS (cron):** `0 9 * * * /path/.venv/bin/python /path/main.py run --trigger cron`
- **Windows (Task Scheduler):**
  ```powershell
  schtasks /Create /SC DAILY /ST 09:00 /TN "DatheonPipeline" /TR "\"C:\path\.venv\Scripts\python.exe\" \"C:\path\main.py\" run --trigger taskscheduler"
  schtasks /Run /TN "DatheonPipeline"
  ```
All paths in the pipeline are relative to the project folder, so it works from any working directory.

## Email setup
1. Copy `.env.example` to `.env` and fill in the SMTP values.
   For **Gmail**: turn on 2-Step Verification, create an **App Password**
   (Google Account → Security → App passwords), and use it as `SMTP_PASSWORD`.
   Host `smtp.gmail.com`, port `587`.
2. Put your address in `config.json → email.to`.
3. Check it: `python main.py test-notify`.

If `SMTP_HOST` is empty, the email is **saved as a `.eml` file in `output/outbox/`** instead of being
sent, so the pipeline can be demonstrated and tested without credentials. Passwords live only in `.env`
(listed in `.gitignore`), never in code or `config.json`.
Optional webhook: set `WEBHOOK_URL` in `.env` and `"webhook": {"enabled": true, "format": "slack"}`
(`slack`, `discord` or `teams`).

## Sample output
Console / `logs/pipeline.log` from `python main.py schedule --every-minutes 1 --run-now`
(run against a local test site):
```
14:01:58 INFO  [pipeline]  === pipeline run 811884df started (trigger=scheduled) ===
14:01:58 INFO  [scraper]   Done: 3 pages, 12 unique records
14:01:58 INFO  [pipeline]  loaded: 12 inserted, 0 updated, 0 unchanged, 0 rejected
14:01:58 INFO  [pipeline]  verification: 21/21 checks passed
14:01:58 INFO  [pipeline]  === pipeline run 811884df finished: SUCCESS in 0.1s ===
14:01:58 INFO  [scheduler] scheduler started - next run at 14:02:58 (Ctrl+C to stop)
14:02:58 INFO  [pipeline]  === pipeline run f9b68d6e started (trigger=scheduled) ===
```
Summary email after a run in which one price changed:
```
Subject: [Datheon Pipeline] SUCCESS - 12 scraped, 0 new, 1 updated (2026-12-06 14:03)

EXTRACT   : 12 records scraped  (snapshot: data/raw/books_20261206_140302.json)
TRANSFORM : 0 rejected, 0 duplicates merged
LOAD      : 0 inserted, 1 updated, 11 unchanged
DATABASE  : 12 books in total, 1 price-history rows added
VERIFY    : 21/21 checks passed

Price changes this run:
  Demo Book 1-0: 11.99 -> 7.49
```
_Replace these with output from your own run on the real site and add screenshots._

## Design decisions
- **Never crashes the timer.** `run_pipeline()` catches every error and returns a summary; a failing
  email channel is logged but cannot fail a good run.
- **Lock file** prevents overlapping runs (e.g. cron and a manual run at once); a lock older than
  2 hours is treated as stale and removed.
- **All-or-nothing load.** The Task 3 loader uses one database transaction, so a failed run never
  leaves partial data. The pipeline also fails (and alerts) if the scrape returns 0 records,
  which usually means the site layout changed or blocked the scraper.
- **Idempotent.** Re-running inserts nothing new; only real changes are updated and recorded in the price history.
- **Warning status.** If data verification fails but the run completed, the email is marked WARNING with the failed checks.
- **Non-zero exit code** on failure, so cron / monitoring tools can detect it.

## Testing
`python -m pytest -q` runs 13 offline tests using a local HTTP server as a stand-in website. They cover
a full run, idempotency, price-change detection, empty-scrape failure alerts, overlapping-run skip,
stale-lock recovery, SMTP delivery (STARTTLS + login, mocked), webhook payloads, scheduler modes and config validation.

## Limitations / future work
- Real SMTP delivery was tested with a mocked SMTP server, not a live mail account.
- Works on server-rendered HTML only (see Task 1 limitations).
- Ideas: retry the whole run with backoff, Slack alerts on failure only, a dashboard of `run_history.jsonl`,
  Docker + cron, or Airflow for larger pipelines.

## What I learned
_Write 3–4 sentences in your own words (scheduling vs cron, logging levels, why a lock file is needed, handling failures)._
