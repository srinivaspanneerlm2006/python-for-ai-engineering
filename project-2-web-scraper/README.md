# Web Scraper

Project 2 of my [*Python for AI Engineering*](../README.md) roadmap: a polite, tested scraper
that covers the main ways to get data from the web:

| Source | Kind | How |
|---|---|---|
| `quotes` | JSON API (quotes.toscrape.com/api) | httpx + strict shape checks |
| `books` | static HTML (books.toscrape.com) | httpx + BeautifulSoup CSS selectors |
| `quotes-js` | page built by JavaScript (quotes.toscrape.com/js) | Playwright (Chromium) + BeautifulSoup |
| `arxiv` | official XML API (export.arxiv.org) | httpx + ElementTree (Atom XML) |

It only fetches allowlisted hosts: the two practice sites built for scraping and arXiv's
official API (at most one request every 3 seconds, as arXiv's API terms ask).

## Status: all milestones done ✅
- **M1 HTTP basics**: client with timeout + User-Agent, URL allowlist (also after redirects),
  status codes → clear errors, the quotes JSON API
- **M1.5 arXiv**: search recent AI research papers through the official API
- **M2 Static HTML**: BeautifulSoup parser for books (price → `Decimal`, rating word → int,
  relative → absolute URLs, full titles)
- **M3 Pagination & politeness**: generators for every source, per-host rate limit, retries
  with exponential backoff + jitter + `Retry-After` (only for timeouts, 429 and 5xx), dedupe
- **M4 Dynamic pages**: Playwright with auto-wait; the browser can only reach allowlisted hosts
- **M5 Pipeline**: Pydantic models → SQLite with `UNIQUE` + upsert → JSON/CSV export, run log
- **M6 Quality**: logging (`-v`/`-vv`), env config, offline tests, ruff, mypy strict
- **Web app**: `web-scraper ui` (standard-library server + vanilla JS, background scrape jobs)

## Web app
```
uv sync
uv run web-scraper ui          # opens http://127.0.0.1:8800/ in your browser (Ctrl+C to stop)
```
- **Overview**: record counts, "Start a scrape" (runs in the background with live progress), recent runs
- **AI papers**: live arXiv search (topic, category, newest/relevant), abstracts, PDF links,
  "Save these" → database, "Saved papers" view
- **Books**: cover grid with search, sort by price/rating, rating and in-stock filters
- **Quotes**: search, tag chips with counts, author links
- CSV / JSON download on every tab; light and dark mode; works on a phone-sized screen

Only one network job runs at a time, the server only listens on 127.0.0.1, and all scraped
text is shown with `textContent` (never as HTML), so a malicious quote cannot run script.

## Command line
```
uv sync
uv run playwright install chromium            # only once, for quotes-js

uv run web-scraper inspect https://quotes.toscrape.com/api/quotes --param page=2
uv run web-scraper quotes --page 1            # one API page   (--json for JSON)
uv run web-scraper books --page 2             # one HTML page
uv run web-scraper quotes-js --pages 2        # JavaScript page through Chromium
uv run web-scraper papers "retrieval augmented generation" --category cs.CL --limit 5 --abstract

uv run web-scraper scrape quotes --pages 10   # many pages -> validate -> dedupe -> SQLite
uv run web-scraper scrape books --pages 5
uv run web-scraper scrape arxiv --topic "LLM agents" --max-results 40
uv run web-scraper db                         # record counts + last runs
uv run web-scraper export books out/books.csv # or .json
uv run web-scraper -v scrape quotes           # progress logs on stderr (-vv: every request)
```
Settings can be changed with environment variables: `WEB_SCRAPER_DB` (default
`data/scraper.db`), `WEB_SCRAPER_TIMEOUT`, `WEB_SCRAPER_INTERVAL`, `WEB_SCRAPER_MAX_ATTEMPTS`.
The allowlist and arXiv's 3-second rule cannot be changed.

## Design
```
cli.py           argparse + printing, exit codes, logging setup
web/server.py    local web app: JSON API + static page, background jobs (same pipeline)
   ↓
pipeline.py      SOURCES registry -> Batch(records, rejected) -> dedupe -> save -> RunReport
   ↓                                   ↓                                        ↓
sources:  quotes_api.py (JSON)   books_html.py (HTML)   arxiv_api.py (XML)   storage.py  SQLite upsert
          quotes_js.py (Playwright, async)                                   export.py   JSON / CSV
   ↓
models.py        Pydantic records (Quote, Book, Paper) + validate_record
fetching.py      Fetcher: allowlist, httpx.Client, status -> errors, retries
politeness.py    RateLimiter, RetryPolicy (backoff + jitter), Retry-After
config.py        Settings (+ from_env)          errors.py  ScraperError family
```
Two kinds of bad data are handled differently: if the page **structure** changes
(a tag/key is missing) the parser raises `ParseError` and the run stops loudly; if one
record has a bad **value** (rating 7, empty title) only that record is rejected and reported.

## Quality checks
```
uv run pytest      # 134 tests, no live network (MockTransport, saved fixtures,
                   # and Chromium served from fixtures by Playwright routing)
uv run ruff check . && uv run mypy
```
