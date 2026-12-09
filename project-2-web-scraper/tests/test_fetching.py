"""HTTP layer: what we send, and how every kind of failure is classified."""

import httpx
import pytest

from web_scraper.config import Settings
from web_scraper.errors import BlockedUrlError, FetchError, HttpStatusError, ParseError
from web_scraper.fetching import build_client, check_url, describe, get, get_json, status_advice

URL = "https://quotes.toscrape.com/api/quotes"


def client_for(handler: object) -> httpx.Client:
    return build_client(Settings(), httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_request_has_user_agent_accept_and_query_params(settings: Settings) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    with client_for(handler) as client:
        assert get_json(client, URL, settings, params={"page": 2, "tag": "life & love"}) == {
            "ok": True
        }
    request = seen[0]
    assert request.method == "GET"
    assert request.headers["User-Agent"].startswith("web-scraper-learning/")
    assert "application/json" in request.headers["Accept"]
    # params are URL-encoded for us: space -> '+', '&' -> '%26'
    assert str(request.url) == f"{URL}?page=2&tag=life+%26+love"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://quotes.toscrape.com/x", "Only http/https"),
        ("file:///etc/passwd", "Only http/https"),
        ("http://localhost:8080/admin", "not on the allowlist"),
        ("http://169.254.169.254/latest/meta-data", "not on the allowlist"),
        ("https://quotes.toscrape.com.evil.example/", "not on the allowlist"),
    ],
)
def test_check_url_blocks_everything_off_the_allowlist(
    settings: Settings, url: str, message: str
) -> None:
    with pytest.raises(BlockedUrlError, match=message):
        check_url(url, settings)
    assert check_url("https://BOOKS.toscrape.com/index.html", settings)  # host is case-insensitive


@pytest.mark.parametrize(
    ("status", "words"),
    [(400, "retrying will not help"), (403, "do not try"), (404, "does not exist"),
     (429, "Retry-After"), (500, "temporary"), (503, "temporary"), (418, "not accepted")],
)  # fmt: skip
def test_error_statuses_raise_with_advice(settings: Settings, status: int, words: str) -> None:
    with (
        client_for(lambda request: httpx.Response(status)) as client,
        pytest.raises(HttpStatusError, match=words) as caught,
    ):
        get(client, URL, settings)
    assert caught.value.status_code == status
    assert words in status_advice(status)


def test_timeout_and_network_errors_become_fetch_error(settings: Settings) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("server too slow", request=request)

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name resolution failed", request=request)

    with client_for(slow) as client, pytest.raises(FetchError, match="Timed out after 2s"):
        get(client, URL, settings)
    with client_for(offline) as client, pytest.raises(FetchError, match="Network error"):
        get(client, URL, settings)


def test_redirect_is_followed_but_must_stay_on_allowlist(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "https://quotes.toscrape.com/new"})
        if request.url.path == "/leave":
            return httpx.Response(302, headers={"Location": "http://localhost/secret"})
        return httpx.Response(200, text="moved here")

    with client_for(handler) as client:
        response = get(client, "https://quotes.toscrape.com/old", settings)
        assert (str(response.url), response.text) == (
            "https://quotes.toscrape.com/new",
            "moved here",
        )
        assert [r.status_code for r in response.history] == [301]
        with pytest.raises(BlockedUrlError):
            get(client, "https://quotes.toscrape.com/leave", settings)


def html_page(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>hi</html>", headers={"Content-Type": "text/html"})


def broken_json(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="{not json", headers={"Content-Type": "application/json"})


def test_get_json_rejects_html_and_broken_json(settings: Settings) -> None:
    with client_for(html_page) as client, pytest.raises(ParseError, match="'text/html'"):
        get_json(client, URL, settings)
    with client_for(broken_json) as client, pytest.raises(ParseError, match="Invalid JSON"):
        get_json(client, URL, settings)


def test_describe_shows_request_and_response_parts(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="x" * 500, headers={"Content-Type": "text/plain", "X-Other": "1"}
        )

    with client_for(handler) as client:
        info = describe(get(client, URL, settings), preview_chars=10)
    assert (info.method, info.status_code, info.reason) == ("GET", 200, "OK")
    assert info.body_bytes == 500 and info.body_preview == "x" * 10
    assert info.response_headers == {"content-type": "text/plain", "content-length": "500"}
    assert "user-agent" in info.request_headers
    assert info.elapsed_ms is None  # fake transport: no real timing
