"""Source 1: the JSON API at quotes.toscrape.com/api/quotes?page=N.

Decision tree (roadmap 2.4): an official JSON endpoint exists, so we use it.
No HTML parsing and no browser: HTTPX -> JSON -> validate -> Python objects.

JSON text is NOT a Python dict. json.loads() turns the text into Python
objects, and those objects can still be the wrong shape: a missing key, a null,
a number where text was expected. So we check the shape here, in one place, and
turn it into typed dataclasses that the rest of the program can trust.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from web_scraper.errors import ParseError
from web_scraper.fetching import Fetcher
from web_scraper.models import Quote, validate_record

API_URL = "https://quotes.toscrape.com/api/quotes"
SITE_URL = "https://quotes.toscrape.com"


@dataclass(frozen=True, slots=True)
class QuotePage:
    page: int
    has_next: bool
    quotes: tuple[Quote, ...]
    rejected: tuple[str, ...] = ()  # quotes whose VALUES broke a model rule


# ---------- small shape checks: "where" names the JSON path in error messages ----------


def _require(data: dict[str, Any], key: str, kind: type, where: str) -> Any:
    if key not in data:
        raise ParseError(f"{where}: missing key {key!r}")
    value = data[key]
    # bool is a subclass of int in Python, so True would pass an int check: reject it.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ParseError(f"{where}.{key}: expected {kind.__name__}, got {type(value).__name__}")
    return value


def _clean_text(text: str) -> str:
    """The site wraps every quote in curly quotes and sometimes adds spaces: “ ... ”."""
    return " ".join(text.split()).strip('“”"')


def author_url(slug: str) -> str:
    """The author's page on the site, e.g. https://quotes.toscrape.com/author/Albert-Einstein/

    (The API's `goodreads_link` is a Goodreads path; joined to this site it gives a 404,
    so we build the site's own author URL from the slug. Both quote sources do this,
    so the same quote from the API and from the JS page is stored identically.)
    """
    return f"{SITE_URL}/author/{slug}/"


def _author_data(data: Any, where: str) -> dict[str, object]:
    if not isinstance(data, dict):
        raise ParseError(f"{where}: expected object, got {type(data).__name__}")
    slug = _require(data, "slug", str, where)
    return {
        "name": _require(data, "name", str, where),
        "slug": slug,
        "profile_url": author_url(slug),
    }


def _quote_data(data: Any, where: str) -> dict[str, object]:
    """STRUCTURE check (keys and types) -> plain dict. VALUES are checked by the Quote model."""
    if not isinstance(data, dict):
        raise ParseError(f"{where}: expected object, got {type(data).__name__}")
    tags = _require(data, "tags", list, where)
    if not all(isinstance(tag, str) for tag in tags):
        raise ParseError(f"{where}.tags: every tag must be text")
    return {
        "text": _clean_text(_require(data, "text", str, where)),
        "author": _author_data(_require(data, "author", dict, where), f"{where}.author"),
        "tags": tuple(tags),
    }


def parse_quote_page(data: Any) -> QuotePage:
    """Python objects from json.loads() -> QuotePage, or ParseError saying exactly what is wrong."""
    if not isinstance(data, dict):
        raise ParseError(f"response: expected a JSON object, got {type(data).__name__}")
    raw_quotes = _require(data, "quotes", list, "response")
    page = _require(data, "page", int, "response")
    has_next = _require(data, "has_next", bool, "response")
    quotes: list[Quote] = []
    rejected: list[str] = []
    for i, raw in enumerate(raw_quotes):
        where = f"response.quotes[{i}]"
        quote, reason = validate_record(Quote, _quote_data(raw, where), where)
        if quote is not None:
            quotes.append(quote)
        else:
            rejected.append(reason or where)
    return QuotePage(page, has_next, tuple(quotes), tuple(rejected))


def fetch_quote_page(fetcher: Fetcher, page: int = 1) -> QuotePage:
    if page < 1:
        raise ValueError("page starts at 1")
    # params= builds the query string for us: ?page=2 (and escapes special characters)
    return parse_quote_page(fetcher.get_json(API_URL, params={"page": page}))


def iter_quote_pages(fetcher: Fetcher, *, max_pages: int = 100) -> Iterator[QuotePage]:
    """Yield page 1, 2, 3 ... until the API says has_next=false (or max_pages, a safety cap).

    A generator (`yield`): each page is fetched only when the caller asks for it.
    """
    for number in range(1, max_pages + 1):
        page = fetch_quote_page(fetcher, number)
        yield page
        if not page.has_next:
            return
