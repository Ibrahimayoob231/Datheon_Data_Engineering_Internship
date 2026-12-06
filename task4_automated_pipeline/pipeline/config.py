"""Load settings from config.json (+ secrets from .env / environment)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url


class ConfigError(Exception):
    pass


def load_dotenv(path: Path) -> None:
    """Tiny .env reader: KEY=VALUE lines. Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Settings:
    base_dir: Path
    site: dict
    database_url: str
    batch_size: int
    keep_raw: int
    stale_lock_minutes: int
    schedule: dict
    email: dict
    webhook: dict

    # All paths hang off the project folder, so cron / Task Scheduler can start
    # the job from any working directory.
    @property
    def logs_dir(self) -> Path: return self.base_dir / "logs"
    @property
    def raw_dir(self) -> Path: return self.base_dir / "data" / "raw"
    @property
    def output_dir(self) -> Path: return self.base_dir / "output"
    @property
    def outbox_dir(self) -> Path: return self.output_dir / "outbox"
    @property
    def history_file(self) -> Path: return self.output_dir / "run_history.jsonl"
    @property
    def lock_file(self) -> Path: return self.output_dir / "pipeline.lock"


def _absolute_db_url(url: str, base: Path) -> str:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database not in (None, "", ":memory:"):
        db = Path(parsed.database)
        if not db.is_absolute():
            db = base / db
        return f"sqlite:///{db.as_posix()}"
    return url


def load_settings(config_path: str = "config.json") -> Settings:
    path = Path(config_path).resolve()
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")
    base = path.parent
    load_dotenv(base / ".env")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid JSON: {exc}") from exc

    site = data.get("site") or {}
    for key in ("start_url", "item_selector", "next_selector", "fields"):
        if not site.get(key):
            raise ConfigError(f"config 'site.{key}' is required")

    email = {"enabled": False, "to": [], "from": "", "subject_prefix": "[Pipeline]",
             "send_on": ["success", "warning", "failed"], **(data.get("email") or {})}
    if os.environ.get("EMAIL_TO"):
        email["to"] = [a.strip() for a in os.environ["EMAIL_TO"].split(",") if a.strip()]

    return Settings(
        base_dir=base,
        site=site,
        database_url=_absolute_db_url(data.get("database_url", "sqlite:///output/pipeline.db"), base),
        batch_size=int(data.get("batch_size", 500)),
        keep_raw=int(data.get("keep_raw_snapshots", 10)),
        stale_lock_minutes=int(data.get("stale_lock_minutes", 120)),
        schedule={"mode": "daily", "at": "09:00", "every_minutes": 60, "day": "monday",
                  **(data.get("schedule") or {})},
        email=email,
        webhook={"enabled": False, "format": "slack", **(data.get("webhook") or {})},
    )
