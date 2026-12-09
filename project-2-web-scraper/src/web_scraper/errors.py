"""One exception family for the whole scraper.

Callers (the CLI today, the pipeline later) catch ScraperError once and
print a clean message, instead of showing httpx/json internals to the user.
"""


class ScraperError(Exception):
    """Base class: every expected failure in this project."""


class BlockedUrlError(ScraperError):
    """URL is not on the allowlist (or not http/https). We never fetch it."""


class FetchError(ScraperError):
    """The request never got a usable HTTP answer: DNS, connection, timeout..."""


class HttpStatusError(ScraperError):
    """The server answered, but with a 4xx/5xx status code."""

    def __init__(
        self, status_code: int, url: str, advice: str, retry_after: str | None = None
    ) -> None:
        super().__init__(f"HTTP {status_code} for {url}: {advice}")
        self.status_code = status_code
        self.url = url
        self.retry_after = retry_after  # raw Retry-After header, if the server sent one


class ParseError(ScraperError):
    """We got a response, but its content is not the shape we expected."""
