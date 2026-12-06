"""Engine creation and schema setup. Works with SQLite and PostgreSQL."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url

from .models import Base

DEFAULT_URL = "sqlite:///output/library.db"


def utcnow() -> datetime:
    """Naive UTC timestamp (same behaviour on SQLite and PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_engine(url: str | None = None) -> Engine:
    """Priority: explicit url > DATABASE_URL env var > local SQLite file.

    PostgreSQL example: postgresql+psycopg2://user:password@localhost:5432/mydb
    """
    url = url or os.environ.get("DATABASE_URL") or DEFAULT_URL
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database not in (None, "", ":memory:"):
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(url)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_conn, _record):   # SQLite ignores FKs unless asked
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


def init_schema(engine: Engine) -> None:
    """Create all tables if missing (safe to call every run)."""
    Base.metadata.create_all(engine)


def safe_url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=True)
