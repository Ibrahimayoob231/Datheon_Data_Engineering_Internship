#!/usr/bin/env python3
"""
Paginated web scraper: requests + BeautifulSoup -> JSON / CSV.

Default target is https://books.toscrape.com (a sandbox site built for scraping
practice). To scrape another site, pass a JSON config with your own CSS
selectors (see --config and the example at the bottom of this file).

Usage:
    python scraper.py                                  # scrape the demo site
    python scraper.py --max-pages 3 --format csv
    python scraper.py --config my_site.json --format both -o results
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger("scraper")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
    "PortfolioScraper/1.0"
)


# --------------------------------------------------------------------------
# Configuration: which CSS selectors extract which fields
# --------------------------------------------------------------------------
@dataclass
class SiteConfig:
    start_url: str
    item_selector: str                     # one match per record (card/row)
    next_selector: str                     # the "next page" link
    # field name -> {"selector": css, "attr": attribute or "text", "regex": optional}
    fields: dict = field(default_factory=dict)


BOOKS_CONFIG = SiteConfig(
    start_url="https://books.toscrape.com/catalogue/page-1.html",
    item_selector="article.product_pod",
    next_selector="li.next > a",
    fields={
        "title": {"selector": "h3 > a", "attr": "title"},
        "price": {"selector": "p.price_color", "attr": "text", "regex": r"[\d.]+"},
        "rating": {"selector": "p.star-rating", "attr": "class"},  # e.g. "star-rating Three"
        "in_stock": {"selector": "p.availability", "attr": "text"},
        "url": {"selector": "h3 > a", "attr": "href"},
    },
)

RATING_WORDS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}


# --------------------------------------------------------------------------
# HTTP layer: session, headers, retries with backoff, robots.txt
# --------------------------------------------------------------------------
def build_session(retries: int = 4, backoff: float = 1.0) -> requests.Session:
    """Session that retries transient failures (429/5xx, connection errors)."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    retry = Retry(
        total=retries,
        backoff_factor=backoff,                       # 1s, 2s, 4s, 8s ...
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def robots_allows(session: requests.Session, url: str) -> bool:
    """Check robots.txt. If it can't be fetched, assume allowed."""
    root = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    rp = RobotFileParser()
    try:
        resp = session.get(f"{root}/robots.txt", timeout=10)
        if resp.status_code != 200:
            return True
        rp.parse(resp.text.splitlines())
    except requests.RequestException:
        return True
    return rp.can_fetch(USER_AGENT, url)


def fetch(session: requests.Session, url: str, timeout: float = 15.0) -> BeautifulSoup | None:
    """GET a page and return parsed soup, or None if it ultimately fails."""
    try:
        resp = session.get(url, timeout=timeout)
        resp.raise_for_status()
    except requests.exceptions.RetryError:
        log.error("Gave up after repeated retries: %s", url)
    except requests.exceptions.HTTPError as exc:
        log.error("HTTP error %s for %s", exc.response.status_code, url)
    except requests.exceptions.Timeout:
        log.error("Timed out: %s", url)
    except requests.exceptions.RequestException as exc:
        log.error("Request failed for %s: %s", url, exc)
    else:
        # Let requests guess the encoding from content if headers don't say
        if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
            resp.encoding = resp.apparent_encoding
        return BeautifulSoup(resp.text, "html.parser")
    return None


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------
def extract_field(node, spec: dict, page_url: str):
    """Pull one field out of an item node according to its spec."""
    el = node.select_one(spec["selector"])
    if el is None:
        return None

    attr = spec.get("attr", "text")
    if attr == "text":
        value = el.get_text(" ", strip=True)
    elif attr == "class":
        value = " ".join(el.get("class", []))
    else:
        value = el.get(attr)
        if value and attr in ("href", "src"):
            value = urljoin(page_url, value)

    if value and spec.get("regex"):
        m = re.search(spec["regex"], value)
        value = m.group(0) if m else None
    return value


def parse_items(soup: BeautifulSoup, cfg: SiteConfig, page_url: str) -> list[dict]:
    records = []
    for node in soup.select(cfg.item_selector):
        rec = {name: extract_field(node, spec, page_url) for name, spec in cfg.fields.items()}
        records.append(rec)
    return records


def clean_record(rec: dict) -> dict:
    """Site-specific normalisation (types, readable values). Extend as needed."""
    if rec.get("price") is not None:
        try:
            rec["price"] = float(rec["price"])
        except ValueError:
            rec["price"] = None
    if rec.get("rating"):
        word = rec["rating"].replace("star-rating", "").strip()
        rec["rating"] = RATING_WORDS.get(word)
    if rec.get("in_stock") is not None:
        rec["in_stock"] = "in stock" in rec["in_stock"].lower()
    return rec


def find_next_url(soup: BeautifulSoup, cfg: SiteConfig, page_url: str) -> str | None:
    link = soup.select_one(cfg.next_selector)
    if link and link.get("href"):
        return urljoin(page_url, link["href"])
    return None


# --------------------------------------------------------------------------
# Crawl loop
# --------------------------------------------------------------------------
def scrape(cfg: SiteConfig, max_pages: int | None = None, delay: float = 1.0,
           respect_robots: bool = True) -> list[dict]:
    session = build_session()
    url: str | None = cfg.start_url
    visited: set[str] = set()
    records: list[dict] = []
    seen_keys: set[str] = set()
    page_no = 0

    while url and url not in visited:
        if max_pages is not None and page_no >= max_pages:
            break
        if respect_robots and not robots_allows(session, url):
            log.warning("Blocked by robots.txt, stopping: %s", url)
            break

        visited.add(url)
        page_no += 1
        log.info("Page %d: %s", page_no, url)

        soup = fetch(session, url)
        if soup is None:
            log.error("Stopping: could not load page %d", page_no)
            break

        items = parse_items(soup, cfg, url)
        if not items:
            log.info("No items found on page %d; stopping.", page_no)
            break

        for rec in items:
            rec = clean_record(rec)
            key = rec.get("url") or json.dumps(rec, sort_keys=True)
            if key in seen_keys:           # de-duplicate across pages
                continue
            seen_keys.add(key)
            records.append(rec)

        url = find_next_url(soup, cfg, url)
        if url:
            time.sleep(delay)              # be polite

    log.info("Done: %d pages, %d unique records", page_no, len(records))
    return records


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------
def export_json(records: list[dict], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)


def export_csv(records: list[dict], path: str) -> None:
    if not records:
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig: opens cleanly in Excel
        writer = csv.DictWriter(f, fieldnames=list(records[0].keys()))
        writer.writeheader()
        writer.writerows(records)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def load_config(path: str | None) -> SiteConfig:
    if not path:
        return BOOKS_CONFIG
    with open(path, encoding="utf-8") as f:
        return SiteConfig(**json.load(f))


def main() -> int:
    p = argparse.ArgumentParser(description="Paginated scraper -> JSON/CSV")
    p.add_argument("--config", help="JSON file with start_url, item_selector, next_selector, fields")
    p.add_argument("--max-pages", type=int, help="stop after N pages")
    p.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1.0)")
    p.add_argument("--format", choices=["json", "csv", "both"], default="both")
    p.add_argument("-o", "--output", default="output", help="output file name without extension")
    p.add_argument("--ignore-robots", action="store_true", help="skip the robots.txt check")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    cfg = load_config(args.config)
    records = scrape(cfg, args.max_pages, args.delay, not args.ignore_robots)
    if not records:
        log.error("No records scraped.")
        return 1

    if args.format in ("json", "both"):
        export_json(records, f"{args.output}.json")
        log.info("Wrote %s.json", args.output)
    if args.format in ("csv", "both"):
        export_csv(records, f"{args.output}.csv")
        log.info("Wrote %s.csv", args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# --------------------------------------------------------------------------
# Example config for a job board (save as jobs.json and run with --config):
#
# {
#   "start_url": "https://example.com/jobs?page=1",
#   "item_selector": "div.job-card",
#   "next_selector": "a[rel='next']",
#   "fields": {
#     "title":    {"selector": "h2.title",   "attr": "text"},
#     "company":  {"selector": ".company",   "attr": "text"},
#     "location": {"selector": ".location",  "attr": "text"},
#     "salary":   {"selector": ".salary",    "attr": "text", "regex": "[\\d,]+"},
#     "url":      {"selector": "h2.title a", "attr": "href"}
#   }
# }
# --------------------------------------------------------------------------
