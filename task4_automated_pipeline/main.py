#!/usr/bin/env python3
"""Automated ETL pipeline CLI.

    python main.py run                       run once now (what cron / Task Scheduler calls)
    python main.py schedule                  stay running and execute on the timer in config.json
    python main.py schedule --every-minutes 1 --run-now     quick demo of the timer
    python main.py test-notify               send a test email / webhook
    python main.py history -n 10             show recent runs
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from pipeline.config import ConfigError, load_settings
from pipeline.logging_setup import setup_logging
from pipeline.runner import RunSummary, run_pipeline
from pipeline.scheduler import build_scheduler, run_forever

log = logging.getLogger("main")


def cmd_run(args, settings) -> int:
    summary = run_pipeline(settings, trigger=args.trigger, notify=not args.no_notify)
    print(f"\nRun {summary.run_id}: {summary.status.upper()} in {summary.duration:.1f}s"
          + (f" - {summary.error}" if summary.error else ""))
    return 1 if summary.status == "failed" else 0      # non-zero exit lets cron/monitoring see failures


def cmd_schedule(args, settings) -> int:
    if args.every_minutes:
        settings.schedule.update(mode="every_minutes", every_minutes=args.every_minutes)

    def job() -> None:
        try:
            run_pipeline(settings, trigger="scheduled")
        except Exception:                               # the timer loop must never die
            log.exception("unexpected error in scheduled run")

    scheduler = build_scheduler(job, settings.schedule)
    log.info("schedule: %s", settings.schedule)
    if args.run_now:
        job()
    run_forever(scheduler)
    return 0


def cmd_test_notify(args, settings) -> int:
    from datetime import datetime
    from pipeline.notify import notify_all
    s = RunSummary(run_id="test0000", trigger="test-notify", started_at=datetime.now(), status="success",
                   extracted=60, inserted=2, updated=1, unchanged=57, total_books=60,
                   checks_passed=21, checks_total=21, duration=1.0,
                   price_changes=[{"title": "Example Book", "old": 20.0, "new": 18.5}],
                   log_lines=["(test notification)"])
    for outcome in notify_all(settings, s) or ["nothing sent (email/webhook disabled in config.json?)"]:
        print(outcome)
    return 0


def cmd_history(args, settings) -> int:
    if not settings.history_file.exists():
        print("No runs recorded yet.")
        return 0
    rows = [json.loads(l) for l in settings.history_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"{'run':<9} {'started':<20} {'status':<8} {'scraped':>7} {'new':>4} {'upd':>4} {'secs':>6}  trigger")
    for r in rows[-args.n:]:
        print(f"{r['run_id']:<9} {r['started_at'].replace('T', ' '):<20} {r['status']:<8} "
              f"{r['extracted']:>7} {r['inserted']:>4} {r['updated']:>4} {r['duration']:>6}  {r['trigger']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Automated scrape -> ETL -> load -> notify pipeline")
    p.add_argument("--config", default="config.json")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run the pipeline once")
    r.add_argument("--no-notify", action="store_true", help="skip email/webhook")
    r.add_argument("--trigger", default="manual", help="label stored with the run (cron, taskscheduler...)")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("schedule", help="run on a timer until stopped")
    s.add_argument("--every-minutes", type=int, help="override schedule.mode from config.json")
    s.add_argument("--run-now", action="store_true", help="also run once immediately")
    s.set_defaults(func=cmd_schedule)

    t = sub.add_parser("test-notify", help="send a test notification")
    t.set_defaults(func=cmd_test_notify)

    h = sub.add_parser("history", help="show recent runs")
    h.add_argument("-n", type=int, default=10)
    h.set_defaults(func=cmd_history)

    args = p.parse_args()
    try:
        settings = load_settings(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(settings.logs_dir)
    return args.func(args, settings)


if __name__ == "__main__":
    sys.exit(main())
