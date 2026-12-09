"""Web UI API, tested through WebApp.dispatch() (no sockets, no live network)."""

import json
import threading
from http import HTTPStatus
from typing import Any

import httpx
import pytest
from conftest import FIXTURES, json_route, load_fixture, make_fetcher, read_fixture, route_map

from web_scraper.config import Settings
from web_scraper.web.server import Response, WebApp

ATOM = "application/atom+xml"
BOOKS = "https://books.toscrape.com/catalogue/page-1.html"


def fake_sites(request: httpx.Request) -> httpx.Response:
    if request.url.host == "export.arxiv.org":
        body = (FIXTURES / "arxiv_rag_3.xml").read_bytes()
        return httpx.Response(200, headers={"content-type": ATOM}, content=body)
    if request.url.host == "books.toscrape.com":
        return route_map({BOOKS: (200, "text/html", read_fixture("books_page1.html"))})(request)
    return json_route({1: load_fixture("quotes_api_page1.json")})(request)


@pytest.fixture
def app(settings: Settings) -> WebApp:
    return WebApp(settings, lambda: make_fetcher(fake_sites, settings), background=False)


def call(app: WebApp, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    raw = json.dumps(body).encode() if body is not None else b""
    response: Response = app.dispatch(method, path, raw, "application/json")
    data = json.loads(response.body) if "json" in response.content_type else response.body
    return response.status, data


def test_static_files_and_security_routes(app: WebApp) -> None:
    page = app.dispatch("GET", "/")
    assert page.status == 200 and b"<title>Web Scraper</title>" in page.body
    assert app.dispatch("GET", "/app.js").content_type.startswith("text/javascript")
    assert app.dispatch("GET", "/../pyproject.toml").status == HTTPStatus.NOT_FOUND
    assert app.dispatch("DELETE", "/api/overview").status == HTTPStatus.METHOD_NOT_ALLOWED
    assert WebApp.host_allowed("127.0.0.1:8800") and WebApp.host_allowed("localhost")
    assert not WebApp.host_allowed("evil.example:8800")


def test_empty_overview(app: WebApp) -> None:
    status, data = call(app, "GET", "/api/overview")
    assert status == 200
    assert data["counts"] == {"quotes": 0, "books": 0, "arxiv": 0} and data["runs"] == []


def test_scrape_then_browse_books(app: WebApp) -> None:
    status, job = call(app, "POST", "/api/scrape", {"source": "books", "pages": 1})
    assert status == HTTPStatus.ACCEPTED
    status, job = call(app, "GET", "/api/job")
    assert job["state"] == "done" and job["new"] == 20 and job["pages"] == 1

    _, data = call(app, "GET", "/api/records?source=books&sort=-price&limit=3")
    assert data["total"] == 20 and len(data["items"]) == 3
    prices = [float(b["price"]) for b in data["items"]]
    assert prices == sorted(prices, reverse=True)

    _, five = call(app, "GET", "/api/records?source=books&min_rating=5")
    assert five["total"] == 4 and all(b["rating"] == 5 for b in five["items"])
    _, found = call(app, "GET", "/api/records?source=books&q=attic")
    assert [b["title"] for b in found["items"]] == ["A Light in the Attic"]

    _, overview = call(app, "GET", "/api/overview")
    assert overview["counts"]["books"] == 20 and overview["runs"][0]["new"] == 20


def test_quotes_tags_facets_and_filter(app: WebApp) -> None:
    call(app, "POST", "/api/scrape", {"source": "quotes", "pages": 1})
    _, data = call(app, "GET", "/api/records?source=quotes")
    assert data["total"] == 10
    tags = dict(data["facets"]["tags"])
    assert tags["inspirational"] == 3 and tags["life"] == 2  # counted across the 10 quotes
    _, life = call(app, "GET", "/api/records?source=quotes&tag=life")
    assert life["total"] == 2 and all("life" in q["tags"] for q in life["items"])


def test_live_paper_search_and_save(app: WebApp) -> None:
    status, data = call(app, "GET", "/api/papers/search?topic=rag&category=cs.CL&limit=3")
    assert status == 200 and data["total"] == 3278 and len(data["papers"]) == 3
    assert data["papers"][0]["pdf_url"] == "https://arxiv.org/pdf/2612.13150v1"

    call(app, "POST", "/api/scrape", {"source": "arxiv", "topic": "rag", "max_results": 3})
    _, saved = call(app, "GET", "/api/records?source=arxiv")
    assert saved["total"] == 3


def test_export_download(app: WebApp) -> None:
    call(app, "POST", "/api/scrape", {"source": "books", "pages": 1})
    response = app.dispatch("GET", "/api/export?source=books&format=csv")
    assert response.status == 200 and response.content_type.startswith("text/csv")
    assert response.headers["Content-Disposition"].startswith('attachment; filename="books-')
    assert response.body.decode().startswith("title,url,price")


@pytest.mark.parametrize(
    ("method", "path", "body", "message"),
    [
        ("POST", "/api/scrape", {"source": "twitter"}, "'source' must be one of"),
        ("POST", "/api/scrape", {"source": "books", "pages": 99}, "between 1 and 20"),
        ("POST", "/api/scrape", {"source": "books", "pages": True}, "whole number"),
        ("POST", "/api/scrape", {"source": "arxiv"}, "needs a topic"),
        ("POST", "/api/scrape", {"source": "arxiv", "topic": "x", "max_results": 501},
         "between 1 and 500"),
        ("POST", "/api/scrape", {"source": "arxiv", "topic": "x", "category": "cs.AI OR 1"},
         "not an arXiv category"),
        ("GET", "/api/records?source=../../etc", None, "'source' must be one of"),
        ("GET", "/api/records?source=books&limit=5000", None, "between 1 and 200"),
        ("GET", "/api/papers/search?topic=", None, "Type a topic"),
        ("GET", "/api/papers/search?topic=rag&sort=random", None, "recent or relevance"),
    ],
)  # fmt: skip
def test_bad_input_is_400(app: WebApp, method: str, path: str, body: Any, message: str) -> None:
    status, data = call(app, method, path, body)
    assert status == HTTPStatus.BAD_REQUEST and message in data["error"]


def test_post_needs_json_content_type(app: WebApp) -> None:
    """A cross-site HTML form can only send form/text bodies: refusing them blocks CSRF."""
    response = app.dispatch(
        "POST", "/api/scrape", b"source=books", "application/x-www-form-urlencoded"
    )
    assert response.status == HTTPStatus.BAD_REQUEST


def test_site_failure_is_a_failed_job_not_a_crash(settings: Settings) -> None:
    app = WebApp(
        settings, lambda: make_fetcher(lambda r: httpx.Response(404), settings), background=False
    )
    call(app, "POST", "/api/scrape", {"source": "books", "pages": 2})
    _, job = call(app, "GET", "/api/job")
    assert job["state"] == "failed" and "HTTP 404" in job["error"]
    status, data = call(app, "GET", "/api/papers/search?topic=rag")
    assert status == HTTPStatus.BAD_GATEWAY and "HTTP 404" in data["error"]


def test_only_one_network_job_at_a_time(settings: Settings) -> None:
    release = threading.Event()

    def slow(request: httpx.Request) -> httpx.Response:
        release.wait(5)
        return fake_sites(request)

    app = WebApp(settings, lambda: make_fetcher(slow, settings), background=True)
    status, _ = call(app, "POST", "/api/scrape", {"source": "quotes", "pages": 1})
    assert status == HTTPStatus.ACCEPTED
    status, data = call(app, "POST", "/api/scrape", {"source": "books", "pages": 1})
    assert status == HTTPStatus.CONFLICT and "already running" in data["error"]
    status, _ = call(app, "GET", "/api/papers/search?topic=rag")
    assert status == HTTPStatus.CONFLICT
    release.set()
    for _ in range(100):
        _, job = call(app, "GET", "/api/job")
        if job["state"] != "running":
            break
        threading.Event().wait(0.02)
    assert job["state"] == "done" and job["new"] == 10
