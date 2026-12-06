"""Rotating file log + console log, and a per-run log capture."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"
_TAG = "_pipeline_handler"


def setup_logging(logs_dir: Path, level: int = logging.INFO) -> None:
    """Idempotent: replaces handlers it added earlier, never duplicates them."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, _TAG, False):
            root.removeHandler(h)
            h.close()
    root.setLevel(level)
    fmt = logging.Formatter(FORMAT, DATEFMT)

    file_handler = RotatingFileHandler(logs_dir / "pipeline.log", maxBytes=1_000_000,
                                       backupCount=5, encoding="utf-8")
    console = logging.StreamHandler()
    for h in (file_handler, console):
        h.setFormatter(fmt)
        setattr(h, _TAG, True)
        root.addHandler(h)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


class RunLogCapture(logging.Handler):
    """Collects the formatted log lines of ONE run so they can be emailed."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.setFormatter(logging.Formatter(FORMAT, DATEFMT))
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))
