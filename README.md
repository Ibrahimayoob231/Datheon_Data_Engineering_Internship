# Paginated Web Scraper

**Internship – Week 1 Project**
Name: _<your name>_  |  Mentor: _<mentor name>_  |  Date: _<date>_

A Python tool that walks through a multi-page website (e-commerce listings, job
postings, etc.), extracts structured records from the HTML, and saves them as
**JSON** and **CSV**.

## 1. Objectives

- Send HTTP requests reliably (headers, timeouts, retries).
- Parse HTML with BeautifulSoup and CSS selectors.
- Navigate pagination automatically.
- Handle errors without crashing.
- Export clean, structured data.

## 2. Tech Stack

| Tool | Purpose |
|---|---|
| Python 3.9+ | Language |
| `requests` | HTTP client, sessions, retry adapter |
| `beautifulsoup4` | HTML parsing |
| `csv`, `json` (stdlib) | Export |
| `argparse`, `logging` (stdlib) | CLI and progress logs |
| `pytest` | Tests |

## 3. Project Structure

```
web-scraper-project/
├── scraper.py            # main program
├── configs/
│   ├── books.json        # selectors for the demo site
│   └── jobs_example.json # template for a job board
├── tests/test_scraper.py # offline unit tests
├── output/               # generated JSON/CSV go here
├── requirements.txt
└── README.md
```

## 4. Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 5. Usage

```bash
# Scrape the demo site (books.toscrape.com), all pages, both formats
python scraper.py -o output/books

# Only the first 3 pages, CSV only
python scraper.py --max-pages 3 --format csv -o output/books

# Scrape a different site using your own selectors
python scraper.py --config configs/jobs_example.json -o output/jobs --delay 2
```

| Option | Meaning |
|---|---|
| `--config FILE` | JSON file describing the site (default: demo site) |
| `--max-pages N` | Stop after N pages |
| `--delay S` | Seconds between requests (default 1) |
| `--format` | `json`, `csv`, or `both` |
| `-o NAME` | Output file name without extension |
| `--ignore-robots` | Skip the robots.txt check (not recommended) |
| `-v` | Debug logging |

### Example output record

```json
{
  "title": "A Light in the Attic",
  "price": 51.77,
  "rating": 3,
  "in_stock": true,
  "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
}
```

## 6. How It Works

1. **Session & headers** – one `requests.Session` with a browser-like
   `User-Agent`, reused for every request (connection pooling).
2. **Retries** – a `urllib3` `Retry` policy retries 429/5xx responses and
   connection errors with exponential backoff (1s, 2s, 4s…) and honours
   `Retry-After`.
3. **robots.txt** – checked before each page; the crawl stops if disallowed.
4. **Pagination loop** – parse the page, find the "next" link via a CSS
   selector, convert it to an absolute URL, sleep, repeat. It stops when there
   is no next link, a page has no items, a URL repeats, or `--max-pages` is hit.
5. **Parsing** – each field is described by `{selector, attr, regex}`, so a new
   site only needs a new config, not new code. Missing fields become `null`.
6. **Cleaning** – prices → float, star rating words → int, stock text → bool.
7. **De-duplication** – records are keyed by URL so repeats across pages are
   dropped.
8. **Export** – JSON (UTF-8, pretty-printed) and CSV (UTF-8 with BOM so Excel
   shows symbols correctly).

## 7. Testing

```bash
pytest -q
```

Tests run offline using small HTML snippets and cover parsing, cleaning,
missing fields, next-page detection, the pagination loop, failure handling,
and both exporters.

## 8. Challenges & Solutions

| Challenge | Solution |
|---|---|
| Relative links like `../book.html` | `urljoin(page_url, href)` |
| Temporary server errors | `Retry` adapter with backoff |
| Infinite loops if "next" points back | `visited` set |
| Missing tags crash the parser | `select_one` returns `None`; field becomes `null` |
| Wrong characters in Excel | `utf-8-sig` encoding for CSV |

## 9. Limitations & Future Work

- Only works on server-rendered HTML; JavaScript-loaded pages need Playwright
  or the site's underlying JSON API.
- Sites that use `?page=N` without a "next" link would need a URL generator.
- Possible extensions: scrape detail pages, save to SQLite, async requests,
  scheduled runs.

## 10. Ethics

Only scrape sites you are allowed to. Read the site's terms of service, obey
`robots.txt`, keep a polite delay, and don't collect personal data. The demo
site is built for scraping practice.

## 11. What I Learned

_Write 3–4 sentences in your own words (e.g. how CSS selectors work, why
retries/backoff matter, what surprised you)._
