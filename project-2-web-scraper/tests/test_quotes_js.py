"""JavaScript quotes page (M4).

Most tests parse saved RENDERED HTML (no browser). One test drives real
Chromium, but every request it makes is answered from fixtures by
Playwright's router: the network is never used. It is skipped when Chromium
is not installed (`uv run playwright install chromium`).
"""

import asyncio
from pathlib import Path

import pytest
from conftest import read_fixture

from web_scraper.config import Settings
from web_scraper.errors import BlockedUrlError, ParseError
from web_scraper.quotes_js import author_slug, iter_js_quote_pages, parse_js_quote_page

RENDERED = read_fixture("quotes_js_page1_rendered.html")
RAW = read_fixture("quotes_js_page1_raw.html")
URL = "https://quotes.toscrape.com/js/"
# A tiny stand-in for jQuery: the page only uses $.map.
JQUERY = "window.$ = {map: (items, fn) => items.map(fn)};"


def test_parse_rendered_page() -> None:
    page = parse_js_quote_page(RENDERED, URL)
    assert len(page.quotes) == 10 and page.rejected == ()
    first = page.quotes[0]
    assert first.text.startswith("The world as we have created it")
    assert first.author.name == "Albert Einstein"
    assert first.author.slug == "Albert-Einstein"
    assert first.tags == ("change", "deep-thoughts", "thinking", "world")
    assert page.next_url == "https://quotes.toscrape.com/js/page/2/"


def test_raw_html_has_no_quotes_without_javascript() -> None:
    """The whole reason M4 exists: httpx would only ever see this."""
    with pytest.raises(ParseError, match="did JavaScript run"):
        parse_js_quote_page(RAW, URL)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("J.K. Rowling", "J-K-Rowling"),
        ("André Gide", "Andre-Gide"),
        ("Albert Einstein", "Albert-Einstein"),
    ],
)
def test_author_slug(name: str, slug: str) -> None:
    assert author_slug(name) == slug


def test_same_quote_same_key_as_api() -> None:
    """The API and JS pages show the same quotes: their keys match, so storage dedupes them."""
    from conftest import load_fixture

    from web_scraper.quotes_api import parse_quote_page

    api = parse_quote_page(load_fixture("quotes_api_page1.json"))
    js = parse_js_quote_page(RENDERED, URL)
    assert [q.key for q in api.quotes] == [q.key for q in js.quotes]
    assert api.quotes == js.quotes  # identical records -> "unchanged" when both are scraped


def test_blocked_start_url(settings: Settings) -> None:
    async def run() -> None:
        async for _ in iter_js_quote_pages(settings, start_url="https://example.com/"):
            pass

    with pytest.raises(BlockedUrlError):
        asyncio.run(run())


def _chromium_installed() -> bool:
    cache = Path.home() / ".cache" / "ms-playwright"
    return any(cache.glob("chromium*")) if cache.exists() else False


@pytest.mark.browser
@pytest.mark.skipif(not _chromium_installed(), reason="Chromium not installed")
def test_real_browser_runs_the_javascript_offline(settings: Settings) -> None:
    last_page = RAW.replace('<li class="next">', '<li class="no-next">')
    offline = {URL: last_page, "https://quotes.toscrape.com/static/jquery.js": JQUERY}

    async def run() -> list[int]:
        pages = iter_js_quote_pages(settings, offline_responses=offline)
        return [len(page.quotes) async for page in pages]

    assert asyncio.run(run()) == [10]
