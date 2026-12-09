"""The scraping pipeline (M5): one function runs any source end to end.

    source registry -> fetch -> parse -> normalize -> validate -> dedupe -> store -> report
      (SOURCES)      (Fetcher) (bs4/json/xml) (parsers) (Pydantic) (keys)  (SQLite)  (RunReport)

Every source is turned into the same shape, a stream of `Batch`es (one per
page): the valid records + the reasons for rejected ones. After that, the
pipeline does not care whether the data came from JSON, HTML, XML or a browser.

Each page is saved as soon as it arrives. If page 7 fails, pages 1-6 are
already in the database and the run is logged with the error.
"""

import asyncio
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime

from web_scraper import arxiv_api, books_html, quotes_api, quotes_js
from web_scraper.errors import ScraperError
from web_scraper.fetching import Fetcher
from web_scraper.models import Record
from web_scraper.storage import Repository, SaveCounts

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Batch:
    records: tuple[Record, ...]
    rejected: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RunOptions:
    max_pages: int = 3
    topic: str | None = None  # arxiv only
    category: str | None = None  # arxiv only
    max_results: int = 20  # arxiv only


@dataclass(slots=True)
class RunReport:
    source: str
    pages: int = 0
    seen: int = 0  # valid records received, duplicates included
    duplicates: int = 0  # same key seen earlier in this run
    saved: SaveCounts = field(default_factory=SaveCounts)
    rejected: list[str] = field(default_factory=list)
    error: str | None = None


# ---------------- source registry: name -> function producing batches ----------------

SourceFn = Callable[[Fetcher, RunOptions], Iterator[Batch]]


def _quotes(fetcher: Fetcher, options: RunOptions) -> Iterator[Batch]:
    for page in quotes_api.iter_quote_pages(fetcher, max_pages=options.max_pages):
        yield Batch(page.quotes, page.rejected)


def _books(fetcher: Fetcher, options: RunOptions) -> Iterator[Batch]:
    for page in books_html.iter_book_pages(fetcher, max_pages=options.max_pages):
        yield Batch(page.books, page.rejected)


def _arxiv(fetcher: Fetcher, options: RunOptions) -> Iterator[Batch]:
    if not options.topic:
        raise ValueError("the arxiv source needs --topic")
    pages = arxiv_api.iter_papers(
        fetcher, options.topic, options.category, max_results=options.max_results
    )
    for page in pages:
        yield Batch(page.papers, page.rejected)


def _quotes_js(fetcher: Fetcher, options: RunOptions) -> Iterator[Batch]:
    """The browser source is async; the pipeline is sync. asyncio.run bridges them."""

    async def collect() -> list[Batch]:
        pages = quotes_js.iter_js_quote_pages(fetcher.settings, max_pages=options.max_pages)
        return [Batch(page.quotes, page.rejected) async for page in pages]

    yield from asyncio.run(collect())


SOURCES: dict[str, SourceFn] = {
    "quotes": _quotes,
    "books": _books,
    "arxiv": _arxiv,
    "quotes-js": _quotes_js,
}
# Both quote sources describe the same things: store them together, dedupe across them.
STORAGE_NAME = {"quotes-js": "quotes"}


def storage_name(source: str) -> str:
    return STORAGE_NAME.get(source, source)


def run_source(
    source: str,
    fetcher: Fetcher,
    repo: Repository,
    options: RunOptions | None = None,
    *,
    on_page: Callable[[int, SaveCounts], None] | None = None,
) -> RunReport:
    """Scrape one source into the repository. Never raises ScraperError: the
    report's `error` says what stopped the run (and earlier pages stay saved)."""
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}; choose from {', '.join(SOURCES)}")
    options = options or RunOptions()
    report = RunReport(source)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    seen_keys: set[str] = set()
    try:
        for batch in SOURCES[source](fetcher, options):
            report.pages += 1
            report.rejected += batch.rejected
            fresh: list[Record] = []
            for record in batch.records:
                report.seen += 1
                if record.key in seen_keys:
                    report.duplicates += 1
                    continue
                seen_keys.add(record.key)
                fresh.append(record)
            counts = repo.save(storage_name(source), fresh)
            report.saved.add(counts)
            logger.info(
                "%s page %d: %d new, %d updated, %d unchanged, %d rejected",
                source, report.pages, counts.new, counts.updated, counts.unchanged,
                len(batch.rejected),
            )  # fmt: skip
            if on_page:
                on_page(report.pages, counts)
    except ScraperError as error:
        report.error = str(error)
        logger.error("%s stopped after %d page(s): %s", source, report.pages, error)
    for reason in report.rejected:
        logger.warning("rejected: %s", reason)
    repo.log_run(
        storage_name(source), started, report.pages, report.saved, len(report.rejected),
        report.error,
    )  # fmt: skip
    return report
