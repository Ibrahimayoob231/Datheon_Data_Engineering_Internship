"""Offline tests: no network needed."""
import csv, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from bs4 import BeautifulSoup
import scraper

def page(n, with_next=True):
    cards = "".join(
        f'<article class="product_pod"><p class="star-rating Four"></p>'
        f'<h3><a href="b-{n}-{i}.html" title="Book {n}-{i}">x</a></h3>'
        f'<p class="price_color">£{10+i}.99</p><p class="availability">In stock</p></article>'
        for i in range(2))
    nxt = f'<li class="next"><a href="page-{n+1}.html">next</a></li>' if with_next else ""
    return BeautifulSoup(f"<body>{cards}<ul>{nxt}</ul></body>", "html.parser")

def test_parse_and_clean():
    recs = [scraper.clean_record(r) for r in
            scraper.parse_items(page(1), scraper.BOOKS_CONFIG, "http://x.test/catalogue/page-1.html")]
    assert len(recs) == 2
    assert recs[0] == {"title": "Book 1-0", "price": 10.99, "rating": 4, "in_stock": True,
                       "url": "http://x.test/catalogue/b-1-0.html"}

def test_missing_field_is_none():
    soup = BeautifulSoup('<article class="product_pod"></article>', "html.parser")
    rec = scraper.parse_items(soup, scraper.BOOKS_CONFIG, "http://x.test/")[0]
    assert all(v is None for v in rec.values())

def test_next_url():
    assert scraper.find_next_url(page(1), scraper.BOOKS_CONFIG, "http://x.test/c/page-1.html") \
        == "http://x.test/c/page-2.html"
    assert scraper.find_next_url(page(3, False), scraper.BOOKS_CONFIG, "http://x.test/c/page-3.html") is None

def test_pagination_loop_and_dedup(monkeypatch):
    pages = {"http://x.test/c/page-1.html": page(1), "http://x.test/c/page-2.html": page(2),
             "http://x.test/c/page-3.html": page(3, False)}
    monkeypatch.setattr(scraper, "fetch", lambda s, url, timeout=15: pages.get(url))
    cfg = scraper.SiteConfig("http://x.test/c/page-1.html", "article.product_pod",
                             "li.next > a", scraper.BOOKS_CONFIG.fields)
    assert len(scraper.scrape(cfg, delay=0, respect_robots=False)) == 6
    assert len(scraper.scrape(cfg, max_pages=2, delay=0, respect_robots=False)) == 4

def test_failed_page_stops_cleanly(monkeypatch):
    monkeypatch.setattr(scraper, "fetch", lambda s, url, timeout=15: None)
    cfg = scraper.SiteConfig("http://x.test/p1", "div", "a", {})
    assert scraper.scrape(cfg, delay=0, respect_robots=False) == []

def test_exports(tmp_path):
    data = [{"title": "Café", "price": 1.5}]
    scraper.export_json(data, str(tmp_path / "o.json"))
    scraper.export_csv(data, str(tmp_path / "o.csv"))
    assert json.load(open(tmp_path / "o.json", encoding="utf-8")) == data
    assert list(csv.DictReader(open(tmp_path / "o.csv", encoding="utf-8-sig")))[0]["title"] == "Café"
