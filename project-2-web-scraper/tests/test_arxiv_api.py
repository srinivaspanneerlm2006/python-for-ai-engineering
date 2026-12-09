"""arXiv source: real saved Atom XML responses (captured once, politely) + broken variants."""

from datetime import UTC, datetime

import httpx
import pytest
from conftest import FIXTURES, make_fetcher

from web_scraper.arxiv_api import (
    API_URL,
    build_search_query,
    fetch_paper_page,
    iter_papers,
    parse_feed,
    search_params,
)
from web_scraper.config import Settings
from web_scraper.errors import HttpStatusError, ParseError

RAG = (FIXTURES / "arxiv_rag_3.xml").read_bytes()
EMPTY = (FIXTURES / "arxiv_empty.xml").read_bytes()
ERROR = (FIXTURES / "arxiv_error.xml").read_bytes()
ATOM = "application/atom+xml; charset=utf-8"


def test_parse_real_feed() -> None:
    page = parse_feed(RAG)
    assert (page.total_results, page.start, page.entries, page.rejected) == (3278, 0, 3, ())
    paper = page.papers[0]
    assert paper.arxiv_id == "2612.13150" and paper.version == 1
    assert paper.title.startswith("Agentic-Grep: Grep-Centric Context Management")
    assert "\n" not in paper.title and "  " not in paper.summary  # line breaks flattened
    assert paper.authors == ("Yicheng Tao", "Jun Araki", "Lukas Lange")
    assert paper.published == datetime(2026, 12, 8, 13, 18, 6, tzinfo=UTC)
    assert paper.primary_category == "cs.SE"
    assert paper.categories == ("cs.SE", "cs.AI", "cs.CL")
    assert paper.abs_url == "https://arxiv.org/abs/2612.13150v1"
    assert paper.pdf_url == "https://arxiv.org/pdf/2612.13150v1"
    assert paper.key == "2612.13150"  # version-free: v2 of a paper updates the same row


def test_empty_feed_and_api_error() -> None:
    assert parse_feed(EMPTY).papers == ()
    with pytest.raises(ParseError, match="arXiv API error: max_results must be non-negative"):
        parse_feed(ERROR)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda x: b"<not-xml", "not valid XML"),
        (lambda x: b"<html><body>hi</body></html>", "Expected an Atom <feed>"),
        (lambda x: x.replace(b"<title>Agentic", b"<titel>Agentic", 1).replace(
            b"Localization</title>", b"Localization</titel>", 1),
         r"entry\[0\]: missing <atom:title>"),
        (lambda x: x.replace(b"2026-12-08T13:18:06Z", b"yesterday", 1), "bad date 'yesterday'"),
        (lambda x: x.replace(b"<opensearch:totalResults>3278", b"<opensearch:totalResults>many"),
         "totalResults"),
    ],
)  # fmt: skip
def test_schema_drift(change: object, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse_feed(change(RAG))  # type: ignore[operator]


def test_entity_bomb_is_refused() -> None:
    """'Billion laughs': a tiny XML that expands to gigabytes. expat refuses it."""
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
<!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">
<!ENTITY lol5 "&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;">
<!ENTITY lol6 "&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;">
<!ENTITY lol7 "&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;">
<!ENTITY lol8 "&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;">
<!ENTITY lol9 "&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;">]>
<feed xmlns="http://www.w3.org/2005/Atom"><title>&lol9;</title></feed>"""
    with pytest.raises(ParseError, match="not valid XML"):
        parse_feed(bomb)


def test_bad_value_rejects_only_that_paper() -> None:
    broken = RAG.replace(b"http://arxiv.org/abs/2612.13150v1", b"http://arxiv.org/abs/banana", 1)
    page = parse_feed(broken)
    assert len(page.papers) == 2 and page.entries == 3
    assert page.rejected[0].startswith("feed.entry[0]: arxiv_id: String should match pattern")


@pytest.mark.parametrize(
    ("topic", "category", "query"),
    [
        ("transformers", None, "all:transformers"),
        ("retrieval  augmented\ngeneration", "cs.AI",
         'all:"retrieval augmented generation" AND cat:cs.AI'),
        ('RAG" OR all:"x', None, 'all:"RAG OR all: x"'),  # quotes stripped: no injection
    ],
)  # fmt: skip
def test_build_search_query(topic: str, category: str | None, query: str) -> None:
    assert build_search_query(topic, category) == query


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"topic": "  "}, "must not be empty"),
        ({"topic": "x" * 201}, "too long"),
        ({"topic": "rag", "category": "cs.AI OR x"}, "not an arXiv category"),
        ({"topic": "rag", "limit": 0}, "between 1 and 50"),
        ({"topic": "rag", "limit": 51}, "between 1 and 50"),
        ({"topic": "rag", "start": -1}, "0 or more"),
    ],
)
def test_bad_search_input(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        search_params(**kwargs)  # type: ignore[arg-type]


def test_search_params_sorting() -> None:
    params = search_params("rag", sort="relevance", limit=5, start=10)
    assert params["sortBy"] == "relevance" and params["max_results"] == 5
    assert params["start"] == 10


def test_fetch_sends_params_and_checks_content_type(settings: Settings) -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, headers={"content-type": ATOM}, content=RAG)

    page = fetch_paper_page(make_fetcher(handler, settings), "large language models", "cs.CL")
    assert len(page.papers) == 3
    assert str(seen[0].copy_with(query=None)) == API_URL
    assert seen[0].params["search_query"] == 'all:"large language models" AND cat:cs.CL'
    assert seen[0].params["sortBy"] == "submittedDate"

    html = make_fetcher(lambda r: httpx.Response(200, html="<p>hi</p>"), settings)
    with pytest.raises(ParseError, match="Expected XML"):
        fetch_paper_page(html, "rag")


def test_arxiv_400_is_not_retried(settings: Settings) -> None:
    fetcher = make_fetcher(lambda r: httpx.Response(400, content=ERROR), settings)
    with pytest.raises(HttpStatusError, match="HTTP 400"):
        fetch_paper_page(fetcher, "rag")
    assert fetcher.stats.requests == 1


def test_iter_papers_pages_with_start_offset(settings: Settings) -> None:
    starts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        starts.append(request.url.params["start"])
        return httpx.Response(200, headers={"content-type": ATOM}, content=RAG)

    pages = list(iter_papers(make_fetcher(handler, settings), "rag", max_results=7))
    # RAG fixture returns 3 entries per call: start 0, 3, 6 -> 9 >= 7 stops
    assert starts == ["0", "3", "6"]
    assert len(pages) == 3


def test_iter_papers_stops_when_results_run_out(settings: Settings) -> None:
    fetcher = make_fetcher(
        lambda r: httpx.Response(200, headers={"content-type": ATOM}, content=EMPTY), settings
    )
    assert len(list(iter_papers(fetcher, "zzzz", max_results=50))) == 1
