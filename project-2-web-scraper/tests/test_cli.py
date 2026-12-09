"""CLI commands, run with a fake transport (no network)."""

import json
from pathlib import Path

import httpx
import pytest
from conftest import FIXTURES, json_route, load_fixture, read_fixture, route_map

from web_scraper.cli import main
from web_scraper.config import Settings

PAGES = {1: load_fixture("quotes_api_page1.json"), 999: load_fixture("quotes_api_page999.json")}


def fake() -> httpx.MockTransport:
    return httpx.MockTransport(json_route(PAGES))


@pytest.fixture(autouse=True)
def fast_settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every main() call in this file uses the instant, throwaway test settings."""
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls, env=None: settings))


def test_quotes_text_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["quotes"], transport=fake()) == 0
    out = capsys.readouterr().out
    assert "1. “The world as we have created it" in out and "— Albert Einstein" in out
    assert "Page 1: 10 quotes (next: --page 2)" in out

    assert main(["quotes", "--json"], transport=fake()) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["quotes"][0]["author"]["name"] == "Albert Einstein"


def test_quotes_empty_page_and_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["quotes", "--page", "999"], transport=fake()) == 0
    assert "has no quotes (the API still answered 200 OK)" in capsys.readouterr().out
    assert main(["quotes", "--page", "5"], transport=fake()) == 1
    assert "HTTP 404" in capsys.readouterr().err
    with pytest.raises(SystemExit) as caught:  # argparse refuses page 0 before any request
        main(["quotes", "--page", "0"], transport=fake())
    assert caught.value.code == 2


def test_inspect_prints_both_sides(capsys: pytest.CaptureFixture[str]) -> None:
    url = "https://quotes.toscrape.com/api/quotes"
    assert main(["inspect", url, "--param", "page=1", "--preview", "20"], transport=fake()) == 0
    out = capsys.readouterr().out
    assert f"> GET {url}?page=1" in out
    assert "< HTTP/1.1 200 OK" in out and "< content-type: application/json" in out


def test_inspect_blocked_and_bad_param(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", "http://localhost/admin"], transport=fake()) == 1
    assert "not on the allowlist" in capsys.readouterr().err
    with pytest.raises(SystemExit) as caught:
        main(["inspect", "https://quotes.toscrape.com", "--param", "oops"])
    assert caught.value.code == 2


# ---------------- M2-M5 commands ----------------

BOOKS = "https://books.toscrape.com/catalogue/page-1.html"
ARXIV_XML = (FIXTURES / "arxiv_rag_3.xml").read_bytes()


def site() -> httpx.MockTransport:
    """A fake of all three hosts at once."""
    quotes = json_route(PAGES)
    books = route_map({BOOKS: (200, "text/html", read_fixture("books_page1.html"))})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "export.arxiv.org":
            return httpx.Response(
                200, headers={"content-type": "application/atom+xml"}, content=ARXIV_XML
            )
        if request.url.host == "books.toscrape.com":
            return books(request)
        return quotes(request)

    return httpx.MockTransport(handler)


def test_books_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["books"], transport=site()) == 0
    out = capsys.readouterr().out
    assert "A Light in the Attic" in out and "£ 51.77" in out and "★★★☆☆" in out
    assert "Page 1: 20 books (next: --page 2)" in out
    assert main(["books", "--json"], transport=site()) == 0
    assert json.loads(capsys.readouterr().out)[0]["price"] == "51.77"


def test_papers_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["papers", "retrieval augmented generation", "--limit", "3"], transport=site()) == 0
    out = capsys.readouterr().out
    assert "1. Agentic-Grep" in out and "Yicheng Tao, Jun Araki, Lukas Lange" in out
    assert "3 of 3,278 matching papers (sorted by recent)" in out
    assert main(["papers", "rag", "--json", "--abstract"], transport=site()) == 0
    assert json.loads(capsys.readouterr().out)[0]["arxiv_id"] == "2612.13150"
    assert main(["papers", "rag", "--limit", "500"], transport=site()) == 1
    assert "between 1 and 50" in capsys.readouterr().err


def test_scrape_export_db_flow(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, settings: Settings
) -> None:
    assert main(["scrape", "books", "--pages", "2"], transport=site()) == 1  # page 2 is 404
    captured = capsys.readouterr()
    assert "Saved:     20 new, 0 updated, 0 unchanged" in captured.out
    assert "Stopped early: HTTP 404" in captured.err

    assert main(["scrape", "quotes", "--pages", "1"], transport=site()) == 0
    assert main(["scrape", "arxiv", "--topic", "rag", "--max-results", "3"], transport=site()) == 0
    capsys.readouterr()

    assert main(["db"], transport=site()) == 0
    out = capsys.readouterr().out
    assert "books" in out and "20 records" in out and "quotes" in out and "arxiv" in out

    target = tmp_path / "books.csv"
    assert main(["export", "books", str(target)], transport=site()) == 0
    assert "Wrote 20 books records" in capsys.readouterr().out
    assert target.read_text().splitlines()[0].startswith("title,url,price,currency,rating")

    assert main(["scrape", "arxiv"], transport=site()) == 1
    assert "needs --topic" in capsys.readouterr().err


def test_verbose_logs_go_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["-v", "scrape", "quotes", "--pages", "1"], transport=site()) == 0
    captured = capsys.readouterr()
    assert "quotes page 1: 10 new" in captured.err
    assert "quotes page 1" not in captured.out
