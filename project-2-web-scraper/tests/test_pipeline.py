"""M5/M6: models, storage (upsert), export, the pipeline and config."""

import copy
import csv
import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from conftest import json_route, load_fixture, make_fetcher, read_fixture, route_map
from pydantic import ValidationError

from web_scraper.config import Settings
from web_scraper.export import flatten, write_export
from web_scraper.models import Author, Book, Quote
from web_scraper.pipeline import RunOptions, run_source
from web_scraper.storage import Repository

EINSTEIN = Author(
    name="Albert Einstein", slug="Albert-Einstein",
    profile_url="https://quotes.toscrape.com/author/Albert-Einstein/",
)  # fmt: skip


def quote(text: str = "Imagination is everything.", tags: tuple[str, ...] = ("x",)) -> Quote:
    return Quote(text=text, author=EINSTEIN, tags=tags)


# ---------------- models ----------------


def test_book_model_rules() -> None:
    good = {
        "title": "  Dune ", "url": "https://books.toscrape.com/d", "price": "9.99",
        "rating": 5, "in_stock": True, "image_url": "https://books.toscrape.com/i.jpg",
    }  # fmt: skip
    book = Book.model_validate(good)
    assert book.title == "Dune" and book.price == Decimal("9.99")  # stripped, exact money
    for field, bad in [("rating", 6), ("price", "-1"), ("url", "/relative"), ("title", "")]:
        with pytest.raises(ValidationError, match=field):
            Book.model_validate(good | {field: bad})
    with pytest.raises(ValidationError, match="Extra inputs"):
        Book.model_validate(good | {"colour": "red"})  # typo in a field name fails loudly


def test_quote_key_ignores_case_and_is_per_author() -> None:
    assert quote("Hello").key == quote("HELLO").key
    assert quote("Hello").key.startswith("Albert-Einstein:")


# ---------------- storage ----------------


def test_upsert_counts_new_updated_unchanged(tmp_path: Path) -> None:
    with Repository(tmp_path / "s.db") as repo:
        first = repo.save("quotes", [quote("A"), quote("B")])
        assert (first.new, first.updated, first.unchanged) == (2, 0, 0)
        again = repo.save("quotes", [quote("A"), quote("B", tags=("changed",))])
        assert (again.new, again.updated, again.unchanged) == (0, 1, 1)
        assert repo.count() == {"quotes": 2}  # UNIQUE(source, key): never duplicated
        stored = list(repo.iter_records("quotes"))
        assert stored[1]["tags"] == ["changed"]


def test_save_is_all_or_nothing(tmp_path: Path) -> None:
    class Boom(Exception):
        pass

    def records():  # type: ignore[no-untyped-def]
        yield quote("A")
        raise Boom

    with Repository(tmp_path / "s.db") as repo:
        with pytest.raises(Boom):
            repo.save("quotes", records())
        assert repo.count() == {}  # the transaction was rolled back


def test_sql_injection_is_just_text(tmp_path: Path) -> None:
    with Repository(tmp_path / "s.db") as repo:
        repo.save("quotes", [quote("'); DROP TABLE records; --")])
        assert repo.count() == {"quotes": 1}


# ---------------- export ----------------


def test_flatten() -> None:
    data = {"a": {"b": 1, "c": {"d": None}}, "tags": ["x", "y"], "ok": True}
    assert flatten(data) == {"a.b": "1", "a.c.d": "", "tags": "x; y", "ok": "True"}


def test_export_json_and_csv(tmp_path: Path) -> None:
    rows = [quote("A").model_dump(mode="json"), quote("=HYPERLINK(evil)").model_dump(mode="json")]
    assert write_export(rows, tmp_path / "q.json", "json") == 2
    assert json.loads((tmp_path / "q.json").read_text())[0]["author"]["name"] == "Albert Einstein"

    write_export(rows, tmp_path / "out" / "q.csv", "csv")
    with (tmp_path / "out" / "q.csv").open(newline="") as handle:
        table = list(csv.DictReader(handle))
    assert list(table[0]) == ["text", "author.name", "author.slug", "author.profile_url", "tags"]
    assert table[1]["text"] == "'=HYPERLINK(evil)"  # formula injection neutralised
    assert not list(tmp_path.glob("**/*.tmp"))  # temp files renamed away


# ---------------- pipeline ----------------


def test_pipeline_quotes_end_to_end(settings: Settings) -> None:
    page1 = load_fixture("quotes_api_page1.json")
    page2 = copy.deepcopy(page1) | {"page": 2, "has_next": False}  # same quotes again
    page2["quotes"][0]["text"] = "   "  # one invalid record
    fetcher = make_fetcher(json_route({1: page1, 2: page2}), settings)
    with Repository(settings.db_path) as repo:
        report = run_source("quotes", fetcher, repo, RunOptions(max_pages=5))
        assert report.pages == 2 and report.error is None
        assert report.seen == 19 and report.duplicates == 9  # page 2 repeats page 1
        assert report.saved.new == 10 and len(report.rejected) == 1
        # Second run: everything already stored -> unchanged, nothing new.
        again = run_source("quotes", fetcher, repo, RunOptions(max_pages=1))
        assert (again.saved.new, again.saved.unchanged) == (0, 10)
        assert repo.count() == {"quotes": 10}
        assert [r["new"] for r in repo.recent_runs()] == [0, 10]


def test_pipeline_keeps_earlier_pages_when_a_later_page_fails(settings: Settings) -> None:
    url1 = "https://books.toscrape.com/catalogue/page-1.html"
    fetcher = make_fetcher(
        route_map({url1: (200, "text/html", read_fixture("books_page1.html"))}), settings
    )  # page-2 -> 404
    with Repository(settings.db_path) as repo:
        report = run_source("books", fetcher, repo, RunOptions(max_pages=3))
        assert report.pages == 1 and report.saved.new == 20
        assert report.error is not None and "HTTP 404" in report.error
        assert repo.count() == {"books": 20}
        assert repo.recent_runs()[0]["error"].startswith("HTTP 404")


def test_pipeline_arxiv_needs_topic(settings: Settings) -> None:
    fetcher = make_fetcher(lambda r: httpx.Response(500), settings)
    with Repository(settings.db_path) as repo, pytest.raises(ValueError, match="--topic"):
        run_source("arxiv", fetcher, repo, RunOptions())
    with Repository(settings.db_path) as repo, pytest.raises(ValueError, match="unknown source"):
        run_source("twitter", fetcher, repo)


# ---------------- config ----------------


def test_settings_from_env() -> None:
    settings = Settings.from_env(
        {"WEB_SCRAPER_DB": "/tmp/x.db", "WEB_SCRAPER_TIMEOUT": "5", "WEB_SCRAPER_INTERVAL": "2"}
    )
    assert settings.db_path == Path("/tmp/x.db") and settings.timeout_seconds == 5.0
    assert settings.request_interval_seconds == 2.0
    assert dict(settings.host_intervals)["export.arxiv.org"] == 3.0  # not configurable
    assert Settings.from_env({}) == Settings()


@pytest.mark.parametrize(
    "env",
    [{"WEB_SCRAPER_TIMEOUT": "fast"}, {"WEB_SCRAPER_TIMEOUT": "0"},
     {"WEB_SCRAPER_INTERVAL": "-1"}, {"WEB_SCRAPER_MAX_ATTEMPTS": "99"}],
)  # fmt: skip
def test_bad_env_fails_at_startup(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Settings.from_env(env)
