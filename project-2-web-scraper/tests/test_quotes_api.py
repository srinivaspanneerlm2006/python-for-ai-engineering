"""JSON API source: real saved responses + deliberately broken shapes."""

import copy
from typing import Any

import pytest
from conftest import json_route, load_fixture, make_fetcher

from web_scraper.config import Settings
from web_scraper.errors import HttpStatusError, ParseError
from web_scraper.models import Author
from web_scraper.quotes_api import fetch_quote_page, iter_quote_pages, parse_quote_page


def test_parse_real_page_one() -> None:
    page = parse_quote_page(load_fixture("quotes_api_page1.json"))
    assert (page.page, page.has_next, len(page.quotes)) == (1, True, 10)
    first = page.quotes[0]
    assert first.text.startswith("The world as we have created it")
    assert not first.text.startswith("“") and not first.text.endswith("”")  # curly quotes removed
    assert first.author == Author(
        name="Albert Einstein",
        slug="Albert-Einstein",
        profile_url="https://quotes.toscrape.com/author/Albert-Einstein/",
    )
    assert first.tags == ("change", "deep-thoughts", "thinking", "world")


def test_empty_page_is_valid_even_with_200() -> None:
    page = parse_quote_page(load_fixture("quotes_api_page999.json"))
    assert (page.page, page.has_next, page.quotes) == (999, False, ())


def _broken(change: str) -> Any:
    data = copy.deepcopy(load_fixture("quotes_api_page1.json"))
    match change:
        case "missing quotes":
            del data["quotes"]
        case "null page":
            data["page"] = None
        case "page is bool":
            data["page"] = True
        case "missing author name":
            del data["quotes"][3]["author"]["name"]
        case "tag not text":
            data["quotes"][0]["tags"].append(7)
        case "quote not object":
            data["quotes"][1] = "just text"
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("missing quotes", "response: missing key 'quotes'"),
        ("null page", "response.page: expected int, got NoneType"),
        ("page is bool", "response.page: expected int, got bool"),
        ("missing author name", r"response.quotes\[3\].author: missing key 'name'"),
        ("tag not text", r"response.quotes\[0\].tags: every tag must be text"),
        ("quote not object", r"response.quotes\[1\]: expected object, got str"),
    ],
)
def test_schema_drift_is_reported_with_json_path(change: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse_quote_page(_broken(change))


def test_top_level_must_be_object() -> None:
    with pytest.raises(ParseError, match="expected a JSON object, got list"):
        parse_quote_page([1, 2])


def test_bad_value_rejects_one_quote_not_the_page() -> None:
    """Structure OK but a VALUE breaks a model rule: that quote is skipped and reported."""
    data = copy.deepcopy(load_fixture("quotes_api_page1.json"))
    data["quotes"][2]["text"] = "   "
    data["quotes"][4]["author"]["name"] = ""
    page = parse_quote_page(data)
    assert len(page.quotes) == 8
    assert len(page.rejected) == 2
    assert page.rejected[0].startswith("response.quotes[2]: text: String should have at least")
    assert "response.quotes[4]: author.name" in page.rejected[1]


def test_fetch_quote_page_through_fake_api(settings: Settings) -> None:
    fetcher = make_fetcher(json_route({1: load_fixture("quotes_api_page1.json")}), settings)
    assert len(fetch_quote_page(fetcher, 1).quotes) == 10
    with pytest.raises(HttpStatusError, match="HTTP 404"):
        fetch_quote_page(fetcher, 2)
    assert fetcher.stats.retries == 0  # 404 is permanent: never retried
    with pytest.raises(ValueError):
        fetch_quote_page(fetcher, 0)


def test_iter_quote_pages_stops_at_has_next_false(settings: Settings) -> None:
    page1 = load_fixture("quotes_api_page1.json")
    page2 = copy.deepcopy(page1) | {"page": 2, "has_next": False}
    fetcher = make_fetcher(json_route({1: page1, 2: page2, 3: page1}), settings)
    pages = list(iter_quote_pages(fetcher))
    assert [p.page for p in pages] == [1, 2]  # page 3 is never requested
    assert fetcher.stats.requests == 2


def test_iter_quote_pages_respects_max_pages(settings: Settings) -> None:
    fetcher = make_fetcher(json_route({1: load_fixture("quotes_api_page1.json")}), settings)
    assert len(list(iter_quote_pages(fetcher, max_pages=1))) == 1
