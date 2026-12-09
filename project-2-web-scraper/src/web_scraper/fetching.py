"""Fetcher: the only module that talks HTTP.

HTTP is the protocol: the rules for the request and response text that travel
over the network. httpx is the library: Python code that writes and reads that
text for us. (The module is not named `http.py` because that would shadow
Python's own `http` package.)

One request/response round trip:

    client ──► GET /api/quotes?page=1      (method + URL + query params)
               User-Agent: web-scraper...   (request headers)
    server ◄── 200 OK                       (status code)
               Content-Type: application/json  (response headers)
               {"quotes": [...]}            (body)
"""

import json
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from web_scraper.config import Settings
from web_scraper.errors import (
    BlockedUrlError,
    FetchError,
    HttpStatusError,
    ParseError,
    ScraperError,
)
from web_scraper.politeness import RETRYABLE_STATUS, RateLimiter, RetryPolicy, parse_retry_after

logger = logging.getLogger(__name__)

# What each failing status usually means, and what we should do about it (roadmap 2.7).
STATUS_ADVICE = {
    400: "bad request: check the URL and parameters (retrying will not help)",
    401: "authentication required: we do not log in or bypass access control",
    403: "access denied: respect it, do not try to get around it",
    404: "not found: the page or resource does not exist (retrying will not help)",
    429: "rate limited: slow down and respect the Retry-After header",
}

Params = dict[str, str | int]


def status_advice(status_code: int) -> str:
    if status_code in STATUS_ADVICE:
        return STATUS_ADVICE[status_code]
    if status_code >= 500:
        return "server error: often temporary, a later retry with backoff may work"
    return "client error: the request was not accepted"


def check_url(url: str, settings: Settings) -> str:
    """Refuse anything that is not http(s) on an allowlisted host.

    Fetching any URL a user types is dangerous (SSRF): it could point at
    http://localhost:8080/admin or a cloud metadata address. An allowlist is the
    simplest safe rule.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedUrlError(f"Only http/https URLs are allowed, got {url!r}")
    host = (parts.hostname or "").lower()
    if host not in settings.allowed_hosts:
        allowed = ", ".join(sorted(settings.allowed_hosts))
        raise BlockedUrlError(f"Host {host!r} is not on the allowlist ({allowed})")
    return url


def build_client(settings: Settings, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """A configured client. Use it with `with`, so its connections are closed.

    One Client reuses the same TCP/TLS connection for many requests to a host,
    which is much faster than a new connection per request (httpx.get() does that).
    `transport` lets tests swap the network for a fake (httpx.MockTransport).
    """
    return httpx.Client(
        headers={
            "User-Agent": settings.user_agent,
            "Accept": "application/json, application/atom+xml, text/html",
        },
        timeout=httpx.Timeout(settings.timeout_seconds),
        follow_redirects=True,
        transport=transport,
    )


def get(
    client: httpx.Client, url: str, settings: Settings, params: Params | None = None
) -> httpx.Response:
    """GET a URL. Returns only successful (2xx) responses; everything else raises ScraperError."""
    check_url(url, settings)
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException:
        # TimeoutException is a TransportError too, so it must be caught first.
        raise FetchError(f"Timed out after {settings.timeout_seconds:g}s: {url}") from None
    except httpx.TransportError as error:
        raise FetchError(f"Network error for {url}: {error}") from None

    # After redirects the final URL can be on another host: check it as well.
    check_url(str(response.url), settings)
    if response.is_error:  # 4xx or 5xx
        raise HttpStatusError(
            response.status_code,
            str(response.url),
            status_advice(response.status_code),
            retry_after=response.headers.get("retry-after"),
        )
    return response


def get_json(
    client: httpx.Client, url: str, settings: Settings, params: Params | None = None
) -> Any:
    """GET and parse a JSON body into Python objects (dict / list / str / int / ...)."""
    response = get(client, url, settings, params)
    content_type = response.headers.get("content-type", "")
    if "json" not in content_type:
        raise ParseError(f"Expected JSON from {response.url}, got Content-Type {content_type!r}")
    try:
        # response.json() == json.loads(response.text): JSON text -> Python objects
        return response.json()
    except json.JSONDecodeError as error:
        raise ParseError(f"Invalid JSON from {response.url}: {error}") from None


# ---------------- Fetcher: every source's single door to the network (M3) ----------------


@dataclass(slots=True)
class FetchStats:
    requests: int = 0  # attempts actually sent
    retries: int = 0
    waited_seconds: float = 0.0  # politeness + backoff sleeps


class Fetcher:
    """httpx client + settings + rate limiter + retry policy, in one object.

    Sources call fetcher.get_json / get_html / get_xml and never think about
    timeouts, User-Agent, allowlists, rate limits or retries again.
    """

    def __init__(
        self,
        client: httpx.Client,
        settings: Settings,
        *,
        limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.client = client
        self.settings = settings
        self.sleep = sleep
        self.limiter = limiter or RateLimiter(
            settings.request_interval_seconds, dict(settings.host_intervals), sleep=sleep
        )
        self.retry = retry or RetryPolicy(max_attempts=settings.max_attempts)
        self.rng = rng or random.Random()
        self.stats = FetchStats()

    def get(self, url: str, params: Params | None = None) -> httpx.Response:
        host = (urlsplit(url).hostname or "").lower()
        for attempt in range(1, self.retry.max_attempts + 1):
            self.stats.waited_seconds += self.limiter.wait(host)
            self.stats.requests += 1
            try:
                return get(self.client, url, self.settings, params)
            except (FetchError, HttpStatusError) as error:
                delay = self._retry_delay(error, attempt)
                if delay is None:
                    raise
                logger.warning(
                    "Attempt %d/%d failed (%s); retrying in %.1fs",
                    attempt, self.retry.max_attempts, error, delay,
                )  # fmt: skip
                self.stats.retries += 1
                self.stats.waited_seconds += delay
                self.sleep(delay)
        raise AssertionError("unreachable")  # the loop always returns or raises

    def _retry_delay(self, error: ScraperError, attempt: int) -> float | None:
        """Seconds to wait before the next attempt, or None = do not retry."""
        if attempt >= self.retry.max_attempts:
            return None
        if isinstance(error, HttpStatusError):
            if error.status_code not in RETRYABLE_STATUS:
                return None  # 400/401/403/404: asking again gives the same answer
            server_says = parse_retry_after(error.retry_after)
            if server_says is not None:
                if server_says > self.retry.max_delay:
                    return None  # "come back in an hour": give up politely instead of hanging
                return server_says
        return self.retry.backoff(attempt, self.rng)

    def _get_typed(self, url: str, params: Params | None, expected: str) -> httpx.Response:
        response = self.get(url, params)
        content_type = response.headers.get("content-type", "")
        if expected not in content_type:
            got = f"got Content-Type {content_type!r}"
            raise ParseError(f"Expected {expected.upper()} from {response.url}, {got}")
        return response

    def get_json(self, url: str, params: Params | None = None) -> Any:
        response = self._get_typed(url, params, "json")
        try:
            return response.json()
        except json.JSONDecodeError as error:
            raise ParseError(f"Invalid JSON from {response.url}: {error}") from None

    def get_html(self, url: str, params: Params | None = None) -> tuple[str, str]:
        """(HTML text, final URL). The final URL is needed to resolve relative links."""
        response = self._get_typed(url, params, "html")
        return response.text, str(response.url)

    def get_xml(self, url: str, params: Params | None = None) -> bytes:
        # bytes, not text: the XML parser reads the encoding from the <?xml ...?> line itself
        return self._get_typed(url, params, "xml").content


# ---------------- for the `inspect` command: show a response's anatomy ----------------

INTERESTING_HEADERS = (
    "content-type",
    "content-length",
    "server",
    "cache-control",
    "date",
    "retry-after",
)


@dataclass(frozen=True, slots=True)
class ResponseInfo:
    method: str
    url: str
    http_version: str
    status_code: int
    reason: str
    elapsed_ms: int | None  # None when unknown (fake transports in tests do not time)
    request_headers: dict[str, str]
    response_headers: dict[str, str]
    body_bytes: int
    body_preview: str


def _elapsed_ms(response: httpx.Response) -> int | None:
    try:
        return round(response.elapsed.total_seconds() * 1000)
    except RuntimeError:  # httpx only knows the time once a real network stream is closed
        return None


def describe(response: httpx.Response, preview_chars: int = 300) -> ResponseInfo:
    request = response.request
    return ResponseInfo(
        method=request.method,
        url=str(request.url),
        http_version=response.http_version,
        status_code=response.status_code,
        reason=response.reason_phrase,
        elapsed_ms=_elapsed_ms(response),
        request_headers={k: v for k, v in request.headers.items() if k.lower() != "cookie"},
        response_headers={
            k: v for k, v in response.headers.items() if k.lower() in INTERESTING_HEADERS
        },
        body_bytes=len(response.content),
        body_preview=response.text[:preview_chars],
    )
