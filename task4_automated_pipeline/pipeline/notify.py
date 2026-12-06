"""Summary notifications: email (smtplib) and webhook (Slack / Discord / Teams)."""
from __future__ import annotations

import html
import logging
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

import requests

from .config import Settings
from .runner import RunSummary

log = logging.getLogger("notify")

COLORS = {"success": "#1a7f37", "warning": "#9a6700", "failed": "#cf222e", "skipped": "#6e7781"}


# --------------------------------------------------------------- formatting
def subject(settings: Settings, s: RunSummary) -> str:
    prefix = settings.email.get("subject_prefix", "[Pipeline]")
    when = f"{s.started_at:%Y-%m-%d %H:%M}"
    if s.status == "failed":
        return f"{prefix} FAILED - {(s.error or 'unknown error')[:80]} ({when})"
    if s.status == "skipped":
        return f"{prefix} SKIPPED ({when})"
    tag = "SUCCESS" if s.status == "success" else "WARNING"
    return f"{prefix} {tag} - {s.extracted} scraped, {s.inserted} new, {s.updated} updated ({when})"


def format_text(s: RunSummary) -> str:
    lines = [f"Pipeline run {s.run_id} - {s.status.upper()}",
             f"Trigger : {s.trigger}",
             f"Started : {s.started_at:%Y-%m-%d %H:%M:%S}   Duration: {s.duration:.1f}s", ""]
    if s.error:
        lines += [f"ERROR   : {s.error}", ""]
    if s.status in ("success", "warning"):
        lines += [
            f"EXTRACT   : {s.extracted} records scraped" + (f"  (snapshot: {s.raw_file})" if s.raw_file else ""),
            f"TRANSFORM : {s.rejected} rejected, {s.duplicates} duplicates merged",
            f"LOAD      : {s.inserted} inserted, {s.updated} updated, {s.unchanged} unchanged",
            f"DATABASE  : {s.total_books} books in total, {s.history_rows} price-history rows added",
            f"VERIFY    : {s.checks_passed}/{s.checks_total} checks passed",
        ]
        if s.failed_checks:
            lines += ["  Failed checks:"] + [f"   - {c}" for c in s.failed_checks]
        if s.price_changes:
            lines += ["", "Price changes this run:"]
            lines += [f"  {c['title'][:50]}: {c['old']:.2f} -> {c['new']:.2f}" for c in s.price_changes]
        if s.rejects_file:
            lines += ["", f"Rejected rows saved to {s.rejects_file}"]
    if s.stages:
        lines += ["", "Stage timings:"]
        lines += [f"  {st.name:<15} {st.seconds:6.2f}s  {st.status}" for st in s.stages]
    if s.status == "failed" and s.log_lines:
        lines += ["", "Last log lines:"] + [f"  {l}" for l in s.log_lines[-15:]]
    lines += ["", "Full run log attached. Persistent log: logs/pipeline.log"]
    return "\n".join(lines)


def format_html(s: RunSummary) -> str:
    e = html.escape
    color = COLORS.get(s.status, "#6e7781")
    rows = []
    if s.status in ("success", "warning"):
        rows = [("Scraped", s.extracted), ("Rejected / duplicates", f"{s.rejected} / {s.duplicates}"),
                ("Inserted", s.inserted), ("Updated", s.updated), ("Unchanged", s.unchanged),
                ("Total books in DB", s.total_books),
                ("Verification", f"{s.checks_passed}/{s.checks_total} checks passed")]
    rows += [("Duration", f"{s.duration:.1f}s"), ("Trigger", s.trigger)]
    body = "".join(f"<tr><td style='padding:4px 12px 4px 0;color:#57606a'>{e(str(k))}</td>"
                   f"<td style='padding:4px 0'><b>{e(str(v))}</b></td></tr>" for k, v in rows)
    extra = ""
    if s.error:
        extra += f"<p style='color:{color}'><b>Error:</b> {e(s.error)}</p>"
    if s.failed_checks:
        extra += "<p><b>Failed checks:</b></p><ul>" + "".join(f"<li>{e(c)}</li>" for c in s.failed_checks) + "</ul>"
    if s.price_changes:
        extra += "<p><b>Price changes this run</b></p><table>" + "".join(
            f"<tr><td style='padding:2px 12px 2px 0'>{e(c['title'][:60])}</td>"
            f"<td>{c['old']:.2f} &rarr; <b>{c['new']:.2f}</b></td></tr>" for c in s.price_changes) + "</table>"
    return (f"<div style='font-family:Segoe UI,Arial,sans-serif;max-width:560px'>"
            f"<h2 style='margin-bottom:0'>Pipeline run <code>{e(s.run_id)}</code></h2>"
            f"<p style='margin-top:4px'><span style='background:{color};color:#fff;padding:2px 10px;"
            f"border-radius:10px;font-size:13px'>{e(s.status.upper())}</span> "
            f"&nbsp;{s.started_at:%Y-%m-%d %H:%M}</p><table>{body}</table>{extra}"
            f"<p style='color:#57606a;font-size:12px'>Run log attached.</p></div>")


# ------------------------------------------------------------------ policy
def should_notify(cfg: dict, status: str) -> bool:
    return bool(cfg.get("enabled")) and status in cfg.get("send_on", [])


# ------------------------------------------------------------------- email
def build_email(settings: Settings, s: RunSummary) -> EmailMessage:
    cfg = settings.email
    msg = EmailMessage()
    msg["Subject"] = subject(settings, s)
    msg["From"] = cfg.get("from") or os.environ.get("SMTP_USER") or "pipeline@localhost"
    msg["To"] = ", ".join(cfg.get("to", []))
    msg.set_content(format_text(s))
    msg.add_alternative(format_html(s), subtype="html")
    msg.add_attachment("\n".join(s.log_lines).encode("utf-8"), maintype="text", subtype="plain",
                       filename=f"run_{s.run_id}.log")
    return msg


def deliver_email(settings: Settings, msg: EmailMessage) -> str:
    """Send through SMTP, or save an .eml file in output/outbox/ when SMTP isn't configured."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        settings.outbox_dir.mkdir(parents=True, exist_ok=True)
        path = settings.outbox_dir / f"email_{datetime.now():%Y%m%d_%H%M%S_%f}.eml"
        path.write_bytes(bytes(msg))
        log.warning("SMTP_HOST not set - email saved to %s instead of being sent", path)
        return f"saved to {path.name}"

    port = int(os.environ.get("SMTP_PORT", "587"))
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    context = ssl.create_default_context()
    if port == 465 or os.environ.get("SMTP_SSL") == "1":
        server = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
    with server:
        if not isinstance(server, smtplib.SMTP_SSL):
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        if user:
            server.login(user, password or "")
        server.send_message(msg)
    return f"sent via {host}:{port}"


def send_email(settings: Settings, s: RunSummary) -> str:
    if not settings.email.get("to"):
        return "skipped (no recipients configured)"
    return deliver_email(settings, build_email(settings, s))


# ----------------------------------------------------------------- webhook
def webhook_payload(settings: Settings, s: RunSummary) -> dict:
    icon = {"success": "OK", "warning": "WARN", "failed": "FAIL", "skipped": "SKIP"}[s.status]
    text = (f"[{icon}] Pipeline run {s.run_id}: {s.status.upper()}\n"
            f"{s.extracted} scraped | {s.inserted} new | {s.updated} updated | {s.unchanged} unchanged | "
            f"{s.checks_passed}/{s.checks_total} checks | {s.duration:.1f}s")
    if s.error:
        text += f"\nError: {s.error}"
    key = "content" if settings.webhook.get("format") == "discord" else "text"
    return {key: text}


def send_webhook(settings: Settings, s: RunSummary) -> str:
    url = os.environ.get("WEBHOOK_URL") or settings.webhook.get("url")
    if not url:
        return "skipped (WEBHOOK_URL not set)"
    resp = requests.post(url, json=webhook_payload(settings, s), timeout=15)
    resp.raise_for_status()
    return f"posted ({resp.status_code})"


# -------------------------------------------------------------------- main
def notify_all(settings: Settings, s: RunSummary) -> list[str]:
    """Send every enabled notification. A failing channel is logged, never raised."""
    outcomes = []
    if s.status == "skipped":
        return outcomes
    channels = [("email", settings.email, send_email), ("webhook", settings.webhook, send_webhook)]
    for name, cfg, sender in channels:
        if not should_notify({"send_on": ["success", "warning", "failed"], **cfg}, s.status):
            continue
        try:
            result = sender(settings, s)
            log.info("%s notification: %s", name, result)
            outcomes.append(f"{name}: {result}")
        except Exception as exc:
            log.error("%s notification FAILED: %s", name, exc)
            outcomes.append(f"{name}: FAILED ({exc})")
    return outcomes
