"""Source: quotes.toscrape.com/js/, a page built by JavaScript in the browser (M4).

Why a browser? The HTML the server sends has NO quotes in it:

    <script>
      var data = [{"text": "...", "author": {...}, "tags": [...]}, ...];
      for (var i in data) { document.write("<div class='quote'>..." + d['text'] + ...); }
    </script>

httpx only downloads that text; it never runs the <script>. A real browser runs
it and the quotes appear. Playwright drives a real Chromium for us.

Split of work (so most of it is testable without a browser):
    Playwright  -> load page, run JavaScript, wait for div.quote, give us the final HTML
    BeautifulSoup (parse_js_quote_page) -> read quotes from that HTML, like M2

async/await: Playwright's async API. While the browser is busy loading a page,
`await` hands control back to the event loop instead of blocking the program.
"""

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from web_scraper.config import Settings
from web_scraper.errors import FetchError, HttpStatusError, ParseError, ScraperError
from web_scraper.fetching import check_url, status_advice
from web_scraper.models import Quote, validate_record
from web_scraper.quotes_api import author_url

START_URL = "https://quotes.toscrape.com/js/"
# Resource types we never need for text data: skipping them makes pages load faster.
SKIPPED_RESOURCES = frozenset({"image", "media", "font", "stylesheet"})


@dataclass(frozen=True, slots=True)
class JsQuotePage:
    url: str
    quotes: tuple[Quote, ...]
    next_url: str | None
    rejected: tuple[str, ...] = ()


def author_slug(name: str) -> str:
    """'J.K. Rowling' -> 'J-K-Rowling', 'André Gide' -> 'Andre-Gide' (same style as the API)."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "-".join(re.findall(r"[A-Za-z0-9]+", ascii_name))


def parse_js_quote_page(html: str, page_url: str) -> JsQuotePage:
    """Rendered HTML (after JavaScript ran) -> JsQuotePage."""
    soup = BeautifulSoup(html, "html.parser")
    boxes = soup.select("div.quote")
    if not boxes:
        raise ParseError(f"{page_url}: no 'div.quote' elements (did JavaScript run?)")
    quotes: list[Quote] = []
    rejected: list[str] = []
    for i, box in enumerate(boxes):
        where = f"{page_url} quote[{i}]"
        text_node, author_node = box.select_one("span.text"), box.select_one("small.author")
        if text_node is None or author_node is None:
            raise ParseError(f"{where}: missing span.text or small.author")
        name = author_node.get_text(strip=True)
        slug = author_slug(name)
        data: dict[str, object] = {
            "text": " ".join(text_node.get_text().split()).strip('“”"'),
            "author": {"name": name, "slug": slug, "profile_url": author_url(slug)},
            "tags": tuple(a.get_text(strip=True) for a in box.select("div.tags a.tag")),
        }
        quote, reason = validate_record(Quote, data, where)
        if quote is not None:
            quotes.append(quote)
        else:
            rejected.append(reason or where)
    next_link = soup.select_one("li.next a")
    href = next_link.get("href") if next_link else None
    next_url = urljoin(page_url, href) if isinstance(href, str) else None
    return JsQuotePage(page_url, tuple(quotes), next_url, tuple(rejected))


async def iter_js_quote_pages(
    settings: Settings,
    *,
    start_url: str = START_URL,
    max_pages: int = 10,
    offline_responses: Mapping[str, str] | None = None,
) -> AsyncIterator[JsQuotePage]:
    """Open Chromium, follow "next" pages, yield each parsed page (an async generator).

    Safety: every request the PAGE makes (scripts, images...) goes through
    `guard`, which aborts anything off the allowlist. A page cannot make our
    browser call another host.

    offline_responses: URL -> body. When given, the browser is served these
    instead of the network (like httpx.MockTransport) and the network is never used.
    """
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import Route, async_playwright
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    check_url(start_url, settings)
    timeout_ms = settings.timeout_seconds * 1000

    async def guard(route: Route) -> None:
        request = route.request
        host = (urlsplit(request.url).hostname or "").lower()
        if host not in settings.allowed_hosts or request.resource_type in SKIPPED_RESOURCES:
            await route.abort()
        elif offline_responses is not None:
            body = offline_responses.get(request.url)
            if body is None:
                await route.fulfill(status=404, body="not in offline fixtures")
            else:
                content_type = "text/javascript" if request.url.endswith(".js") else "text/html"
                await route.fulfill(status=200, body=body, content_type=content_type)
        else:
            await route.continue_()

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                context = await browser.new_context(user_agent=settings.user_agent)
                await context.route("**/*", guard)
                page = await context.new_page()
                url: str | None = start_url
                visited = 0
                while url is not None and visited < max_pages:
                    check_url(url, settings)
                    if visited:  # politeness: same gap as the httpx fetcher
                        await asyncio.sleep(settings.request_interval_seconds)
                    response = await page.goto(url, timeout=timeout_ms)
                    if response is None:
                        raise FetchError(f"No response for {url}")
                    if not response.ok:
                        status = response.status
                        raise HttpStatusError(status, url, status_advice(status))
                    # Auto-wait: Playwright polls until a quote exists (no fixed sleep()).
                    await page.locator("div.quote").first.wait_for(timeout=timeout_ms)
                    parsed = parse_js_quote_page(await page.content(), page.url)
                    yield parsed
                    visited += 1
                    url = parsed.next_url
            finally:
                await browser.close()
    except PlaywrightTimeout:
        raise FetchError(
            f"Timed out after {settings.timeout_seconds:g}s waiting for quotes"
        ) from None
    except PlaywrightError as error:
        if "Executable doesn't exist" in str(error):
            raise ScraperError(
                "Chromium is not installed. Run: uv run playwright install chromium"
            ) from None
        raise FetchError(f"Browser error: {error}") from None
