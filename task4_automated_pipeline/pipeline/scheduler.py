"""Timer: runs the pipeline on a schedule using the `schedule` library."""
from __future__ import annotations

import logging
import time
from typing import Callable

import schedule

log = logging.getLogger("scheduler")

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def build_scheduler(job: Callable[[], object], cfg: dict) -> schedule.Scheduler:
    """modes: every_minutes | hourly | daily | weekly  (times use the machine's local clock)."""
    s = schedule.Scheduler()
    mode = cfg.get("mode", "daily")
    if mode == "every_minutes":
        s.every(int(cfg.get("every_minutes", 60))).minutes.do(job)
    elif mode == "hourly":
        s.every().hour.at(":00").do(job)
    elif mode == "daily":
        s.every().day.at(cfg.get("at", "09:00")).do(job)
    elif mode == "weekly":
        day = str(cfg.get("day", "monday")).lower()
        if day not in WEEKDAYS:
            raise ValueError(f"schedule.day must be one of {WEEKDAYS}")
        getattr(s.every(), day).at(cfg.get("at", "09:00")).do(job)
    else:
        raise ValueError(f"Unknown schedule mode '{mode}' (every_minutes|hourly|daily|weekly)")
    return s


def run_forever(scheduler: schedule.Scheduler, tick: float = 1.0) -> None:
    last = scheduler.next_run
    log.info("scheduler started - next run at %s (Ctrl+C to stop)", last)
    try:
        while True:
            scheduler.run_pending()
            if scheduler.next_run != last:              # a job just ran and was re-scheduled
                last = scheduler.next_run
                log.info("next run at %s", last)
            time.sleep(tick)
    except KeyboardInterrupt:
        log.info("scheduler stopped by user")
