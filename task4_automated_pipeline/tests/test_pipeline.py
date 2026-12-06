"""Offline tests: a local HTTP server stands in for the website; no internet needed."""
import functools
import http.server
import json
import os
import threading
import time
from datetime import datetime
from email import message_from_bytes, policy

import pytest

from pipeline import notify, runner
from pipeline.config import ConfigError, load_settings
from pipeline.lock import RunLock
from pipeline.runner import RunSummary, run_pipeline
from pipeline.scheduler import build_scheduler

FIELDS = {
    "title": {"selector": "h3 > a", "attr": "title"},
    "price": {"selector": "p.price_color", "attr": "text", "regex": "[\\d.]+"},
    "rating": {"selector": "p.star-rating", "attr": "class"},
    "in_stock": {"selector": "p.availability", "attr": "text"},
    "url": {"selector": "h3 > a", "attr": "href"},
}


def write_site(root, price_overrides=None):
    price_overrides = price_overrides or {}
    (root / "catalogue").mkdir(parents=True, exist_ok=True)
    for p in (1, 2, 3):
        cards = ""
        for i in range(3):
            price = price_overrides.get((p, i), 10 + i + p)
            cards += (f'<article class="product_pod"><p class="star-rating Three"></p>'
                      f'<h3><a href="book-{p}-{i}.html" title="Book {p}-{i}">x</a></h3>'
                      f'<p class="price_color">£{price:.2f}</p><p class="availability">In stock</p></article>')
        nxt = f'<li class="next"><a href="page-{p + 1}.html">next</a></li>' if p < 3 else ""
        (root / "catalogue" / f"page-{p}.html").write_text(f"<html><body>{cards}<ul>{nxt}</ul></body></html>",
                                                           encoding="utf-8")


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "www"
    write_site(root)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def settings(tmp_path, site, monkeypatch):
    for var in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "WEBHOOK_URL", "EMAIL_TO", "SMTP_SSL"):
        monkeypatch.delenv(var, raising=False)
    project = tmp_path / "project"
    project.mkdir()
    cfg = {"site": {"start_url": f"{site[1]}/catalogue/page-1.html", "item_selector": "article.product_pod",
                    "next_selector": "li.next > a", "delay": 0, "respect_robots": False, "fields": FIELDS},
           "database_url": "sqlite:///output/test.db",
           "email": {"enabled": True, "to": ["intern@example.com"], "subject_prefix": "[Test]"}}
    (project / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    return load_settings(str(project / "config.json"))


def outbox(settings):
    return sorted(settings.outbox_dir.glob("*.eml")) if settings.outbox_dir.exists() else []


def read_eml(path):
    return message_from_bytes(path.read_bytes(), policy=policy.default)


# ------------------------------------------------------------ full pipeline
def test_successful_run_end_to_end(settings):
    s = run_pipeline(settings, trigger="test")
    assert s.status == "success"
    assert (s.extracted, s.inserted, s.updated, s.unchanged) == (9, 9, 0, 0)
    assert s.checks_total == 21 and s.checks_passed == 21
    assert [st.name for st in s.stages] == ["extract", "transform_load", "verify", "report"]
    # raw snapshot, history, log file all persisted
    assert list(settings.raw_dir.glob("books_*.json"))
    hist = [json.loads(l) for l in settings.history_file.read_text().splitlines()]
    assert hist[-1]["run_id"] == s.run_id and hist[-1]["status"] == "success"
    assert "pipeline run" in (settings.logs_dir / "pipeline.log").read_text()
    # summary email (saved to outbox because SMTP isn't configured)
    (eml,) = outbox(settings)
    mail = read_eml(eml)
    assert "SUCCESS" in mail["Subject"] and mail["To"] == "intern@example.com"
    assert "9 inserted" in mail.get_body(("plain",)).get_content()
    assert any(a.get_filename() == f"run_{s.run_id}.log" for a in mail.iter_attachments())


def test_second_run_is_idempotent_then_detects_price_change(settings, site):
    run_pipeline(settings)
    again = run_pipeline(settings)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 9)
    write_site(site[0], {(1, 0): 5.00})                       # "Book 1-0" gets cheaper
    changed = run_pipeline(settings)
    assert (changed.inserted, changed.updated, changed.unchanged) == (0, 1, 8)
    assert changed.price_changes == [{"title": "Book 1-0", "old": 11.0, "new": 5.0}]
    body = read_eml(outbox(settings)[-1]).get_body(("plain",)).get_content()
    assert "Book 1-0: 11.00 -> 5.00" in body


def test_empty_extract_fails_alerts_and_leaves_db_untouched(settings, monkeypatch):
    monkeypatch.setattr(runner, "scrape", lambda *a, **k: [])
    s = run_pipeline(settings)
    assert s.status == "failed" and "0 records" in s.error
    assert s.stages[0].name == "extract" and s.stages[0].status == "failed"
    assert not (settings.output_dir / "test.db").exists()
    mail = read_eml(outbox(settings)[-1])
    assert "FAILED" in mail["Subject"]
    assert "Last log lines" in mail.get_body(("plain",)).get_content()


def test_overlapping_run_is_skipped_without_email(settings):
    settings.lock_file.parent.mkdir(parents=True, exist_ok=True)
    settings.lock_file.write_text("pid=1")
    s = run_pipeline(settings)
    assert s.status == "skipped" and outbox(settings) == []
    assert settings.lock_file.exists()                        # someone else's lock is untouched


def test_stale_lock_is_recovered(settings):
    settings.lock_file.parent.mkdir(parents=True, exist_ok=True)
    settings.lock_file.write_text("pid=1")
    old = time.time() - 3 * 3600
    os.utime(settings.lock_file, (old, old))
    assert run_pipeline(settings).status == "success"
    assert not settings.lock_file.exists()                    # released after the run


def test_lock_is_released_after_failure(settings, monkeypatch):
    monkeypatch.setattr(runner, "scrape", lambda *a, **k: 1 / 0)
    assert run_pipeline(settings).status == "failed"
    assert not settings.lock_file.exists()


def test_no_notify_flag(settings):
    run_pipeline(settings, notify=False)
    assert outbox(settings) == []


# -------------------------------------------------------------- notifications
class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        FakeSMTP.instances.append(self)

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ehlo(self): self.calls.append("ehlo")
    def starttls(self, context=None): self.calls.append("starttls")
    def login(self, u, p): self.calls.append(("login", u, p))
    def send_message(self, msg): self.sent.append(msg)


def test_email_sent_over_smtp_with_starttls_and_login(settings, monkeypatch):
    FakeSMTP.instances.clear()
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    run_pipeline(settings)
    (srv,) = FakeSMTP.instances
    assert (srv.host, srv.port) == ("smtp.example.com", 587)
    assert "starttls" in srv.calls and ("login", "bot@example.com", "secret") in srv.calls
    assert srv.sent[0]["To"] == "intern@example.com" and srv.sent[0]["From"] == "bot@example.com"
    assert outbox(settings) == []                             # really sent, not saved


def test_notification_failure_never_breaks_the_run(settings, monkeypatch):
    def boom(*a, **k): raise OSError("smtp down")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(notify.smtplib, "SMTP", boom)
    s = run_pipeline(settings)
    assert s.status == "success"                              # pipeline result unaffected


def test_webhook_payload_and_policy(settings, monkeypatch):
    sent = {}

    class Resp:
        status_code = 200
        def raise_for_status(self): pass

    monkeypatch.setattr(notify.requests, "post", lambda url, json, timeout: sent.update(url=url, json=json) or Resp())
    monkeypatch.setenv("WEBHOOK_URL", "https://hooks.example.com/abc")
    settings.webhook.update(enabled=True, format="discord")
    settings.email["enabled"] = False
    run_pipeline(settings)
    assert sent["url"] == "https://hooks.example.com/abc"
    assert "content" in sent["json"] and "SUCCESS" in sent["json"]["content"]
    assert notify.should_notify({"enabled": True, "send_on": ["failed"]}, "success") is False
    assert notify.should_notify({"enabled": False, "send_on": ["success"]}, "success") is False


def test_subject_lines():
    s = RunSummary("abc", "t", datetime(2026, 1, 2, 9, 0), status="failed", error="boom")
    class St:  # minimal settings stand-in
        email = {"subject_prefix": "[X]"}
    assert notify.subject(St, s) == "[X] FAILED - boom (2026-01-02 09:00)"


# ------------------------------------------------------------------- scheduler
def test_scheduler_modes_and_running_the_job():
    calls = []
    s = build_scheduler(lambda: calls.append(1), {"mode": "every_minutes", "every_minutes": 5})
    job = s.get_jobs()[0]
    assert (job.interval, job.unit) == (5, "minutes")
    s.run_all()
    assert calls == [1]
    d = build_scheduler(lambda: None, {"mode": "daily", "at": "09:30"}).get_jobs()[0]
    assert (d.unit, d.at_time.hour, d.at_time.minute) == ("days", 9, 30)
    w = build_scheduler(lambda: None, {"mode": "weekly", "day": "friday", "at": "08:00"}).get_jobs()[0]
    assert w.start_day == "friday"
    assert build_scheduler(lambda: None, {"mode": "hourly"}).get_jobs()
    with pytest.raises(ValueError):
        build_scheduler(lambda: None, {"mode": "yearly"})
    with pytest.raises(ValueError):
        build_scheduler(lambda: None, {"mode": "weekly", "day": "funday"})


# ---------------------------------------------------------------------- config
def test_config_validation_and_path_resolution(tmp_path):
    with pytest.raises(ConfigError):
        load_settings(str(tmp_path / "missing.json"))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"site": {"start_url": "http://x"}}))
    with pytest.raises(ConfigError, match="item_selector"):
        load_settings(str(bad))
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"site": {"start_url": "u", "item_selector": "i", "next_selector": "n",
                                       "fields": {"a": {}}}, "database_url": "sqlite:///output/x.db"}))
    st = load_settings(str(ok))
    assert st.database_url == f"sqlite:///{(tmp_path / 'output' / 'x.db').as_posix()}"
    assert st.logs_dir == tmp_path / "logs"
