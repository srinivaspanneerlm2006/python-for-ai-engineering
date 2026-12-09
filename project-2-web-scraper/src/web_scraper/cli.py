"""Command line interface. Only argument parsing and printing live here.

    web-scraper inspect URL              one request/response in full (M1)
    web-scraper quotes --page N          one page of the quotes JSON API (M1)
    web-scraper books --page N           one page of books.toscrape.com HTML (M2)
    web-scraper papers TOPIC             recent arXiv papers on a topic (M1.5)
    web-scraper quotes-js --pages N      quotes from the JavaScript page, via a browser (M4)
    web-scraper scrape SOURCE            many pages -> validate -> dedupe -> SQLite (M3/M5)
    web-scraper export SOURCE FILE       SQLite -> JSON or CSV (M5)
    web-scraper db                       what is stored, and the last runs (M5)
    web-scraper ui                       the web app: search, browse, scrape, export

Exit codes: 0 ok, 1 scraper error (or partial run), 2 bad command syntax, 130 Ctrl+C.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from web_scraper import arxiv_api, books_html, quotes_api, quotes_js
from web_scraper.config import Settings
from web_scraper.errors import ScraperError
from web_scraper.export import Format, write_export
from web_scraper.fetching import Fetcher, build_client, describe
from web_scraper.models import Record
from web_scraper.pipeline import SOURCES, RunOptions, run_source, storage_name
from web_scraper.storage import Repository


@dataclass(frozen=True, slots=True)
class Context:
    """What every command handler gets."""

    fetcher: Fetcher
    settings: Settings
    args: argparse.Namespace


def parse_param(text: str) -> tuple[str, str]:
    """'page=2' -> ('page', '2'). Used by --param."""
    key, sep, value = text.partition("=")
    if not sep or not key:
        raise argparse.ArgumentTypeError(f"expected key=value, got {text!r}")
    return key, value


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, got {value}")
    return value


def print_json(records: Sequence[Record] | dict[str, Any]) -> None:
    if isinstance(records, dict):
        data: Any = records
    else:
        data = [record.model_dump(mode="json") for record in records]
    print(json.dumps(data, ensure_ascii=False, indent=2))


def print_rejected(rejected: Sequence[str]) -> None:
    for reason in rejected:
        print(f"  skipped invalid record: {reason}", file=sys.stderr)


# ---------------- commands ----------------


def cmd_inspect(ctx: Context) -> int:
    """Show one request/response in full: the best way to *see* HTTP."""
    args = ctx.args
    response = ctx.fetcher.get(args.url, params=dict(args.param) or None)
    info = describe(response, preview_chars=args.preview)
    print(f"> {info.method} {info.url}")
    for name, value in info.request_headers.items():
        print(f"> {name}: {value}")
    timing = f"   ({info.elapsed_ms} ms)" if info.elapsed_ms is not None else ""
    print(f"\n< {info.http_version} {info.status_code} {info.reason}{timing}")
    for name, value in info.response_headers.items():
        print(f"< {name}: {value}")
    print(f"\nBody: {info.body_bytes} bytes. First {len(info.body_preview)} characters:")
    print(info.body_preview)
    return 0


def cmd_quotes(ctx: Context) -> int:
    page = quotes_api.fetch_quote_page(ctx.fetcher, ctx.args.page)
    print_rejected(page.rejected)
    if ctx.args.json:
        print_json(
            {
                "page": page.page,
                "has_next": page.has_next,
                "quotes": [q.model_dump(mode="json") for q in page.quotes],
            }
        )
        return 0
    if not page.quotes:
        print(f"Page {page.page} has no quotes (the API still answered 200 OK).")
        return 0
    for number, quote in enumerate(page.quotes, start=1):
        print(f"{number:>2}. “{quote.text}”")
        print(f"    — {quote.author.name}   [{', '.join(quote.tags) or 'no tags'}]")
    more = f"next: --page {page.page + 1}" if page.has_next else "last page"
    print(f"\nPage {page.page}: {len(page.quotes)} quotes ({more})")
    return 0


def cmd_books(ctx: Context) -> int:
    url = f"https://books.toscrape.com/catalogue/page-{ctx.args.page}.html"
    html, final_url = ctx.fetcher.get_html(url)
    page = books_html.parse_book_page(html, final_url)
    print_rejected(page.rejected)
    if ctx.args.json:
        print_json(page.books)
        return 0
    for number, book in enumerate(page.books, start=1):
        stars = "★" * book.rating + "☆" * (5 - book.rating)
        stock = "in stock" if book.in_stock else "OUT of stock"
        print(f"{number:>2}. {book.title[:60]:<60}  £{book.price:>6}  {stars}  {stock}")
    more = f"next: --page {ctx.args.page + 1}" if page.next_url else "last page"
    print(f"\nPage {ctx.args.page}: {len(page.books)} books ({more})")
    return 0


def cmd_papers(ctx: Context) -> int:
    args = ctx.args
    page = arxiv_api.fetch_paper_page(
        ctx.fetcher, args.topic, args.category, limit=args.limit, sort=args.sort
    )
    print_rejected(page.rejected)
    if args.json:
        print_json(page.papers)
        return 0
    if not page.papers:
        print(f"No arXiv papers match {args.topic!r}.")
        return 0
    for number, paper in enumerate(page.papers, start=1):
        authors = ", ".join(paper.authors[:3]) + (" et al." if len(paper.authors) > 3 else "")
        print(f"{number:>2}. {paper.title}")
        print(f"    {authors}")
        print(f"    {paper.published:%Y-%m-%d}  [{paper.primary_category}]  {paper.abs_url}")
        if args.abstract:
            print(f"    {paper.summary}")
        print()
    print(f"{len(page.papers)} of {page.total_results:,} matching papers (sorted by {args.sort})")
    return 0


def cmd_quotes_js(ctx: Context) -> int:
    async def collect() -> list[quotes_js.JsQuotePage]:
        pages = quotes_js.iter_js_quote_pages(ctx.settings, max_pages=ctx.args.pages)
        return [page async for page in pages]

    pages = asyncio.run(collect())
    quotes = [quote for page in pages for quote in page.quotes]
    for page in pages:
        print_rejected(page.rejected)
    if ctx.args.json:
        print_json(quotes)
        return 0
    for number, quote in enumerate(quotes, start=1):
        print(f"{number:>2}. “{quote.text}”  — {quote.author.name}")
    print(f"\n{len(quotes)} quotes from {len(pages)} page(s), rendered by Chromium")
    return 0


def cmd_scrape(ctx: Context) -> int:
    args = ctx.args
    options = RunOptions(
        max_pages=args.pages, topic=args.topic, category=args.category,
        max_results=args.max_results,
    )  # fmt: skip
    if args.source == "arxiv" and not args.topic:
        raise ValueError(
            "scrape arxiv needs --topic, e.g. --topic 'retrieval augmented generation'"
        )

    def progress(page: int, counts: Any) -> None:
        print(f"  page {page}: {counts.new} new, {counts.updated} updated, "
              f"{counts.unchanged} unchanged", file=sys.stderr)  # fmt: skip

    with Repository(ctx.settings.db_path) as repo:
        report = run_source(args.source, ctx.fetcher, repo, options, on_page=progress)
    s, stats = report.saved, ctx.fetcher.stats
    print(f"Source:    {report.source} -> table key '{storage_name(report.source)}' "
          f"in {ctx.settings.db_path}")  # fmt: skip
    print(f"Pages:     {report.pages}")
    print(f"Records:   {report.seen} valid ({report.duplicates} duplicates in this run)")
    print(f"Saved:     {s.new} new, {s.updated} updated, {s.unchanged} unchanged")
    print(f"Rejected:  {len(report.rejected)}")
    print(f"HTTP:      {stats.requests} requests, {stats.retries} retries, "
          f"{stats.waited_seconds:.1f}s waiting politely")  # fmt: skip
    print_rejected(report.rejected)
    if report.error:
        print(f"Stopped early: {report.error}", file=sys.stderr)
        return 1
    return 0


def cmd_export(ctx: Context) -> int:
    args = ctx.args
    fmt: Format = args.format or ("csv" if args.output.suffix.lower() == ".csv" else "json")
    with Repository(ctx.settings.db_path) as repo:
        written = write_export(repo.iter_records(storage_name(args.source)), args.output, fmt)
    print(f"Wrote {written} {args.source} records to {args.output} ({fmt.upper()})")
    return 0


def cmd_db(ctx: Context) -> int:
    with Repository(ctx.settings.db_path) as repo:
        counts = repo.count()
        print(f"Database: {ctx.settings.db_path}")
        if not counts:
            print("  (empty: run `web-scraper scrape quotes` first)")
        for source, n in counts.items():
            print(f"  {source:<10} {n:>6} records")
        runs = repo.recent_runs(5)
        if runs:
            print("\nLast runs:")
        for run in runs:
            status = f"ERROR: {run['error']}" if run["error"] else "ok"
            print(f"  #{run['id']} {run['started_at']} {run['source']:<8} pages={run['pages']} "
                  f"new={run['new']} updated={run['updated']} unchanged={run['unchanged']} "
                  f"rejected={run['rejected']}  {status}")  # fmt: skip
    return 0


# ---------------- parser ----------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="web-scraper", description="Polite learning web scraper")
    parser.add_argument("-v", "--verbose", action="count", default=0,
                        help="-v: progress logs, -vv: every HTTP request")  # fmt: skip
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("inspect", help="Show the full request and response for a URL")
    p.add_argument("url")
    p.add_argument("--param", type=parse_param, action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--preview", type=int, default=300, help="body characters to show")
    p.set_defaults(handler=cmd_inspect)

    p = commands.add_parser("quotes", help="One page from the quotes JSON API")
    p.add_argument("--page", type=positive_int, default=1)
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    p.set_defaults(handler=cmd_quotes)

    p = commands.add_parser("books", help="One page of books.toscrape.com (HTML)")
    p.add_argument("--page", type=positive_int, default=1)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_books)

    p = commands.add_parser("papers", help="Search arXiv research papers (official API)")
    p.add_argument("topic", help='e.g. "retrieval augmented generation"')
    p.add_argument("--category", help="arXiv category, e.g. cs.AI, cs.CL, cs.LG")
    p.add_argument("--limit", type=int, default=10, help=f"1-{arxiv_api.MAX_PAGE_SIZE}")
    p.add_argument("--sort", choices=["recent", "relevance"], default="recent")
    p.add_argument("--abstract", action="store_true", help="also print each abstract")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_papers)

    p = commands.add_parser("quotes-js", help="Quotes from the JavaScript page via Chromium")
    p.add_argument("--pages", type=positive_int, default=1)
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_quotes_js)

    p = commands.add_parser("scrape", help="Scrape many pages into the SQLite database")
    p.add_argument("source", choices=list(SOURCES))
    p.add_argument("--pages", type=positive_int, default=3, help="max pages (default 3)")
    p.add_argument("--topic", help="arxiv: search topic")
    p.add_argument("--category", help="arxiv: category such as cs.AI")
    p.add_argument("--max-results", type=positive_int, default=20, help="arxiv: max papers")
    p.set_defaults(handler=cmd_scrape)

    p = commands.add_parser("export", help="Write stored records to JSON or CSV")
    p.add_argument("source", choices=list(SOURCES))
    p.add_argument("output", type=Path, help="file path, e.g. out/quotes.csv")
    p.add_argument("--format", choices=["json", "csv"], help="default: from the file extension")
    p.set_defaults(handler=cmd_export)

    p = commands.add_parser("db", help="Show stored record counts and recent runs")
    p.set_defaults(handler=cmd_db)

    p = commands.add_parser("ui", help="Open the web app in your browser (127.0.0.1 only)")
    p.add_argument("--port", type=int, default=8800)
    p.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    p.set_defaults(handler=None)
    return parser


def setup_logging(verbosity: int) -> None:
    """Logs go to stderr, so stdout stays clean for --json output and pipes."""
    level = logging.WARNING if verbosity == 0 else logging.INFO if verbosity == 1 else logging.DEBUG
    logging.basicConfig(
        level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S", stream=sys.stderr, force=True,
    )  # fmt: skip
    if verbosity < 2:  # httpx logs every request at INFO: show that only with -vv
        logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def main(
    argv: Sequence[str] | None = None,
    transport: httpx.BaseTransport | None = None,
    settings: Settings | None = None,
) -> int:
    """`transport` and `settings` let tests run every command offline and instantly."""
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    try:
        settings = settings or Settings.from_env()
        if args.command == "ui":
            from web_scraper.web.server import run_server  # only loaded when needed

            run_server(settings, args.port, open_browser=not args.no_browser)
            return 0
        with build_client(settings, transport) as client:  # connections closed on exit
            code: int = args.handler(Context(Fetcher(client, settings), settings, args))
            return code
    except (ScraperError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
