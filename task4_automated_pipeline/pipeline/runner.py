"""Orchestrates one full run:  EXTRACT -> TRANSFORM+LOAD -> VERIFY -> REPORT -> NOTIFY."""
from __future__ import annotations

import json
import logging
import time
import traceback
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import text

from db_loader import init_schema, load_records, make_engine, run_checks
from db_loader.cleaning import write_rejects

from .config import Settings
from .lock import PipelineBusy, RunLock
from .logging_setup import RunLogCapture, setup_logging
from .scraper import SiteConfig, scrape

log = logging.getLogger("pipeline")


class PipelineError(Exception):
    pass


@dataclass
class StageResult:
    name: str
    seconds: float
    status: str                      # ok | failed
    detail: str = ""


@dataclass
class RunSummary:
    run_id: str
    trigger: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration: float = 0.0
    status: str = "running"          # success | warning | failed | skipped
    error: Optional[str] = None
    traceback: Optional[str] = None
    stages: list = field(default_factory=list)
    extracted: int = 0
    rejected: int = 0
    duplicates: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    history_rows: int = 0
    db_run_id: Optional[int] = None
    total_books: int = 0
    checks_passed: int = 0
    checks_total: int = 0
    failed_checks: list = field(default_factory=list)
    price_changes: list = field(default_factory=list)
    raw_file: Optional[str] = None
    rejects_file: Optional[str] = None
    log_lines: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("log_lines", "traceback")}
        d["started_at"] = self.started_at.isoformat(timespec="seconds")
        d["finished_at"] = self.finished_at.isoformat(timespec="seconds") if self.finished_at else None
        d["duration"] = round(self.duration, 2)
        d["stages"] = [s.__dict__ for s in self.stages]
        return d


@contextmanager
def _stage(summary: RunSummary, name: str):
    t0 = time.perf_counter()
    log.info("stage '%s' started", name)
    try:
        yield
    except Exception as exc:
        summary.stages.append(StageResult(name, time.perf_counter() - t0, "failed", str(exc)))
        log.error("stage '%s' FAILED: %s", name, exc)
        raise
    summary.stages.append(StageResult(name, time.perf_counter() - t0, "ok"))
    log.info("stage '%s' finished in %.2fs", name, summary.stages[-1].seconds)


def _save_raw(settings: Settings, records: list[dict]) -> str:
    settings.raw_dir.mkdir(parents=True, exist_ok=True)
    path = settings.raw_dir / f"books_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    old = sorted(settings.raw_dir.glob("books_*.json"))[:-max(settings.keep_raw, 1)]
    for p in old:                                       # keep only the newest N snapshots
        p.unlink(missing_ok=True)
    return str(path.relative_to(settings.base_dir))


PRICE_CHANGES_SQL = """
SELECT b.title, prev.price AS old_price, ph.price AS new_price
FROM price_history ph
JOIN books b ON b.id = ph.book_id
JOIN price_history prev ON prev.id = (
    SELECT MAX(p2.id) FROM price_history p2 WHERE p2.book_id = ph.book_id AND p2.id < ph.id)
WHERE ph.load_run_id = :rid
ORDER BY ABS(ph.price - prev.price) DESC, b.title
LIMIT 10"""


def _execute(settings: Settings, summary: RunSummary) -> None:
    site = settings.site

    with _stage(summary, "extract"):
        cfg = SiteConfig(start_url=site["start_url"], item_selector=site["item_selector"],
                         next_selector=site["next_selector"], fields=site["fields"])
        records = scrape(cfg, max_pages=site.get("max_pages"), delay=float(site.get("delay", 1.0)),
                         respect_robots=bool(site.get("respect_robots", True)))
        if not records:
            raise PipelineError("extract returned 0 records (site changed, blocked or unreachable?)")
        summary.raw_file = _save_raw(settings, records)
        log.info("scraped %d records -> %s", len(records), summary.raw_file)

    engine = make_engine(settings.database_url)
    try:
        with _stage(summary, "transform_load"):
            init_schema(engine)
            stats, rejects = load_records(engine, records, source=f"scrape:{site['start_url']}",
                                          batch_size=settings.batch_size)
            summary.db_run_id = stats.run_id
            summary.extracted, summary.rejected, summary.duplicates = stats.rows_read, stats.rejected, stats.duplicates
            summary.inserted, summary.updated, summary.unchanged = stats.inserted, stats.updated, stats.unchanged
            summary.history_rows = stats.history_rows
            if rejects:
                path = settings.output_dir / f"rejects_{summary.run_id}.csv"
                write_rejects(rejects, str(path))
                summary.rejects_file = str(path.relative_to(settings.base_dir))
            log.info("loaded: %d inserted, %d updated, %d unchanged, %d rejected",
                     stats.inserted, stats.updated, stats.unchanged, stats.rejected)

        with _stage(summary, "verify"):
            results = run_checks(engine)
            summary.checks_total = len(results)
            summary.checks_passed = sum(r.passed for r in results)
            summary.failed_checks = [r.name for r in results if not r.passed]
            log.info("verification: %d/%d checks passed", summary.checks_passed, summary.checks_total)

        with _stage(summary, "report"):
            with engine.connect() as conn:
                summary.total_books = conn.execute(text("SELECT COUNT(*) FROM books")).scalar_one()
                rows = conn.execute(text(PRICE_CHANGES_SQL), {"rid": summary.db_run_id}).fetchall()
            summary.price_changes = [{"title": r.title, "old": r.old_price, "new": r.new_price} for r in rows]
    finally:
        engine.dispose()

    summary.status = "success" if not summary.failed_checks else "warning"


def run_pipeline(settings: Settings, trigger: str = "manual", notify: bool = True) -> RunSummary:
    """Run once. Never raises: problems are captured in the returned summary."""
    setup_logging(settings.logs_dir)
    summary = RunSummary(run_id=uuid.uuid4().hex[:8], trigger=trigger, started_at=datetime.now())
    capture = RunLogCapture()
    logging.getLogger().addHandler(capture)
    t0 = time.perf_counter()
    try:
        log.info("=== pipeline run %s started (trigger=%s) ===", summary.run_id, trigger)
        with RunLock(settings.lock_file, settings.stale_lock_minutes):
            _execute(settings, summary)
    except PipelineBusy as exc:
        summary.status, summary.error = "skipped", str(exc)
        log.warning("run %s skipped: %s", summary.run_id, exc)
    except Exception as exc:
        summary.status = "failed"
        summary.error = f"{type(exc).__name__}: {exc}"
        summary.traceback = traceback.format_exc()
        log.error("run %s FAILED: %s", summary.run_id, summary.error)
        log.debug(summary.traceback)
    finally:
        summary.finished_at = datetime.now()
        summary.duration = time.perf_counter() - t0
        log.info("=== pipeline run %s finished: %s in %.1fs ===",
                 summary.run_id, summary.status.upper(), summary.duration)
        logging.getLogger().removeHandler(capture)
        summary.log_lines = capture.lines

    _append_history(settings, summary)
    if notify:
        from .notify import notify_all                   # local import: avoids a cycle
        notify_all(settings, summary)
    return summary


def _append_history(settings: Settings, summary: RunSummary) -> None:
    try:
        settings.history_file.parent.mkdir(parents=True, exist_ok=True)
        with open(settings.history_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(summary.to_dict(), ensure_ascii=False) + "\n")
    except OSError as exc:
        log.error("could not write run history: %s", exc)
