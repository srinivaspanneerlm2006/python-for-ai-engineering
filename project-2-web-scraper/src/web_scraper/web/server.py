"""Local web UI: a small JSON API + one static page, standard library only.

    browser (HTML/CSS/JS) --HTTP+JSON--> RequestHandler --> WebApp.dispatch()
                                                             ├─> pipeline.run_source (same as CLI)
                                                             ├─> arxiv_api (live search)
                                                             └─> Repository (stored records)

Long work runs in the background
--------------------------------
Scraping 10 pages takes 10+ seconds (politeness waits; arXiv needs 3 s per
request). An HTTP request should not hang that long, so:

    POST /api/scrape  -> starts a background thread, answers 202 at once
    GET  /api/job     -> the browser asks every second: "how far are you?"

Only ONE network job runs at a time (`_network` lock): together with the
Fetcher's rate limiter this keeps us polite even if you click many buttons.

Security for a LOCAL app (same rules as Project 1's UI):
  - binds to 127.0.0.1 only; checks the Host header (DNS-rebinding protection)
  - write requests must be Content-Type: application/json (basic CSRF protection)
  - strict Content-Security-Policy; a fixed list of static files
  - every input is validated again here, never trusted from the browser
"""

import json
import logging
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import parse_qs, urlsplit

from web_scraper import arxiv_api
from web_scraper.config import Settings
from web_scraper.errors import ScraperError
from web_scraper.export import Format, export_text
from web_scraper.fetching import Fetcher, build_client
from web_scraper.pipeline import SOURCES, RunOptions, run_source, storage_name
from web_scraper.storage import Repository, SaveCounts

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 16 * 1024
MAX_UI_PAGES = 20
MAX_UI_PAPERS = 500  # 10 arXiv requests x 3 s apart: about 30 s
ALLOWED_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "[::1]"})
STATIC_FILES = {  # URL path -> (file name in web/static, content type)
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' https://books.toscrape.com; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
STORED_SOURCES = ("quotes", "books", "arxiv")  # quotes-js is stored under "quotes"

Payload = dict[str, Any]
Query = dict[str, str]


@dataclass(slots=True)
class Response:
    status: int
    body: bytes = b""
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


class BadRequest(Exception):
    """Invalid input from the browser -> 400."""


class Busy(Exception):
    """Another network job is running -> 409."""


def json_response(data: object, status: int = HTTPStatus.OK) -> Response:
    return Response(status, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))


def error_response(status: int, message: str) -> Response:
    return json_response({"error": message}, status)


def int_param(value: object, name: str, low: int, high: int, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise BadRequest(f"'{name}' must be a whole number")
    try:
        number = int(str(value))
    except ValueError:
        raise BadRequest(f"'{name}' must be a whole number") from None
    if not low <= number <= high:
        raise BadRequest(f"'{name}' must be between {low} and {high}")
    return number


def text_param(value: object, name: str, max_len: int = 200) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BadRequest(f"'{name}' must be text")
    value = value.strip()
    if len(value) > max_len:
        raise BadRequest(f"'{name}' is too long (max {max_len})")
    return value or None


# ---------------- background scrape jobs ----------------


@dataclass(slots=True)
class Job:
    id: int
    source: str
    label: str
    state: str = "running"  # running | done | failed
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    finished_at: str | None = None
    pages: int = 0
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    duplicates: int = 0
    rejected: int = 0
    requests: int = 0
    error: str | None = None

    def on_page(self, page: int, counts: SaveCounts) -> None:
        self.pages = page
        self.new += counts.new
        self.updated += counts.updated
        self.unchanged += counts.unchanged


# ---------------- the application (no sockets: easy to test) ----------------

Handler = Callable[[Query, Payload], Response]


class WebApp:
    def __init__(
        self,
        settings: Settings,
        fetcher_factory: Callable[[], Fetcher] | None = None,
        *,
        background: bool = True,
    ) -> None:
        self.settings = settings
        # ONE long-lived Fetcher: its rate limiter remembers the last call to each host
        # across all browser clicks (a new Fetcher per click would forget arXiv's 3 s).
        self._fetcher_factory = fetcher_factory or (
            lambda: Fetcher(build_client(settings), settings)
        )
        self._fetcher: Fetcher | None = None
        self._network = threading.Lock()  # one network job at a time
        self._background = background  # tests run jobs inline
        self._job: Job | None = None
        self._job_ids = 0
        self._routes: dict[tuple[str, str], Handler] = {
            ("GET", "/api/overview"): self.overview,
            ("GET", "/api/records"): self.records,
            ("GET", "/api/papers/search"): self.search_papers,
            ("POST", "/api/scrape"): self.start_scrape,
            ("GET", "/api/job"): self.job_status,
            ("GET", "/api/export"): self.export,
        }

    @property
    def fetcher(self) -> Fetcher:
        if self._fetcher is None:
            self._fetcher = self._fetcher_factory()
        return self._fetcher

    def close(self) -> None:
        if self._fetcher is not None:
            self._fetcher.client.close()

    @staticmethod
    def host_allowed(host_header: str) -> bool:
        hostname = host_header.rsplit(":", 1)[0] if not host_header.endswith("]") else host_header
        return hostname.lower() in ALLOWED_HOSTNAMES

    def dispatch(
        self, method: str, raw_path: str, body: bytes = b"", content_type: str = ""
    ) -> Response:
        """Route one request to a handler and turn exceptions into HTTP status codes."""
        url = urlsplit(raw_path)
        if method == "GET" and url.path in STATIC_FILES:
            return self._static(url.path)
        handler = self._routes.get((method, url.path))
        if handler is None:
            if any(path == url.path for _, path in self._routes):
                return error_response(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")
            return error_response(HTTPStatus.NOT_FOUND, f"No route for {url.path}")
        query: Query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            payload = self._parse_body(body, content_type) if method == "POST" else {}
            return handler(query, payload)
        except (BadRequest, ValueError) as error:
            return error_response(HTTPStatus.BAD_REQUEST, str(error))
        except Busy as error:
            return error_response(HTTPStatus.CONFLICT, str(error))
        except ScraperError as error:  # the website / API failed: not our server's fault
            return error_response(HTTPStatus.BAD_GATEWAY, str(error))
        except Exception:
            logger.exception("Unhandled error for %s %s", method, url.path)
            return error_response(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal server error")

    @staticmethod
    def _parse_body(body: bytes, content_type: str) -> Payload:
        if content_type.split(";")[0].strip().lower() != "application/json":
            raise BadRequest("Content-Type must be application/json")
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except UnicodeDecodeError, json.JSONDecodeError:
            raise BadRequest("Request body is not valid JSON") from None
        if not isinstance(data, dict):
            raise BadRequest("Request body must be a JSON object")
        return data

    @staticmethod
    def _static(path: str) -> Response:
        name, content_type = STATIC_FILES[path]
        data = resources.files("web_scraper.web").joinpath("static", name).read_bytes()
        return Response(HTTPStatus.OK, data, content_type)

    # ---------------- handlers ----------------

    def overview(self, query: Query, payload: Payload) -> Response:
        with Repository(self.settings.db_path) as repo:
            counts = repo.count()
            runs = [dict(row) for row in repo.recent_runs(8)]
        return json_response(
            {
                "counts": {source: counts.get(source, 0) for source in STORED_SOURCES},
                "runs": runs,
                "db_path": str(self.settings.db_path),
                "sources": list(SOURCES),
                "job": asdict(self._job) if self._job else None,
            }
        )

    def records(self, query: Query, payload: Payload) -> Response:
        """Stored records with search, filters, sorting and paging (done in Python:
        a few thousand rows is tiny, and the JSON column keeps the schema generic)."""
        source = query.get("source", "")
        if source not in STORED_SOURCES:
            raise BadRequest(f"'source' must be one of {', '.join(STORED_SOURCES)}")
        limit = int_param(query.get("limit"), "limit", 1, 200, 24)
        offset = int_param(query.get("offset"), "offset", 0, 1_000_000, 0)
        search = (text_param(query.get("q"), "q") or "").casefold()
        tag = text_param(query.get("tag"), "tag", 60)
        min_rating = int_param(query.get("min_rating"), "min_rating", 0, 5, 0)
        sort = query.get("sort", "")

        with Repository(self.settings.db_path) as repo:
            rows = list(repo.iter_records(source))
        if search:
            rows = [r for r in rows if search in json.dumps(r, ensure_ascii=False).casefold()]
        if tag:
            rows = [r for r in rows if tag in r.get("tags", [])]
        if min_rating:
            rows = [r for r in rows if r.get("rating", 0) >= min_rating]
        if query.get("in_stock") == "1":
            rows = [r for r in rows if r.get("in_stock")]
        rows = _sorted(rows, source, sort)

        facets: dict[str, Any] = {}
        if source == "quotes":
            tag_counts: dict[str, int] = {}
            for row in rows:
                for t in row.get("tags", []):
                    tag_counts[t] = tag_counts.get(t, 0) + 1
            facets["tags"] = sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
        return json_response(
            {"total": len(rows), "items": rows[offset : offset + limit], "facets": facets}
        )

    def search_papers(self, query: Query, payload: Payload) -> Response:
        """Live arXiv search (one API request). Results are NOT stored; use scrape for that."""
        topic = text_param(query.get("topic"), "topic")
        if not topic:
            raise BadRequest("Type a topic to search, e.g. retrieval augmented generation")
        sort = query.get("sort", "recent")
        if sort not in arxiv_api.SORT_PARAMS:
            raise BadRequest("'sort' must be recent or relevance")
        limit = int_param(query.get("limit"), "limit", 1, arxiv_api.MAX_PAGE_SIZE, 10)
        category = text_param(query.get("category"), "category", 20)
        with self._network_slot():
            page = arxiv_api.fetch_paper_page(
                self.fetcher, topic, category, limit=limit,
                sort="recent" if sort == "recent" else "relevance",
            )  # fmt: skip
        return json_response(
            {
                "total": page.total_results,
                "papers": [p.model_dump(mode="json") for p in page.papers],
                "rejected": list(page.rejected),
            }
        )

    def start_scrape(self, query: Query, payload: Payload) -> Response:
        source = payload.get("source")
        if source not in SOURCES:
            raise BadRequest(f"'source' must be one of {', '.join(SOURCES)}")
        options = RunOptions(
            max_pages=int_param(payload.get("pages"), "pages", 1, MAX_UI_PAGES, 3),
            topic=text_param(payload.get("topic"), "topic"),
            category=text_param(payload.get("category"), "category", 20),
            max_results=int_param(payload.get("max_results"), "max_results", 1, MAX_UI_PAPERS, 20),
        )
        if source == "arxiv":
            if not options.topic:
                raise BadRequest("arXiv needs a topic")
            # validate the topic/category now, so a typo is a 400 and not a failed job
            arxiv_api.build_search_query(options.topic, options.category)
        if not self._network.acquire(blocking=False):
            raise Busy("A scrape is already running. Wait for it to finish.")
        self._job_ids += 1
        label = f"{source}: {options.topic}" if source == "arxiv" else source
        job = self._job = Job(self._job_ids, source, label)
        if self._background:
            threading.Thread(target=self._run_job, args=(job, options), daemon=True).start()
        else:
            self._run_job(job, options)
        return json_response(asdict(job), HTTPStatus.ACCEPTED)

    def _run_job(self, job: Job, options: RunOptions) -> None:
        """Runs in the background thread; always releases the network lock."""
        try:
            before = self.fetcher.stats.requests
            with Repository(self.settings.db_path) as repo:
                report = run_source(job.source, self.fetcher, repo, options, on_page=job.on_page)
            job.duplicates = report.duplicates
            job.rejected = len(report.rejected)
            job.requests = self.fetcher.stats.requests - before
            job.error = report.error
            job.state = "failed" if report.error else "done"
        except Exception as error:  # a thread must never die silently
            logger.exception("scrape job %d crashed", job.id)
            job.error, job.state = str(error) or type(error).__name__, "failed"
        finally:
            job.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
            self._network.release()

    def job_status(self, query: Query, payload: Payload) -> Response:
        return json_response(asdict(self._job) if self._job else None)

    def export(self, query: Query, payload: Payload) -> Response:
        source = query.get("source", "")
        if source not in STORED_SOURCES:
            raise BadRequest(f"'source' must be one of {', '.join(STORED_SOURCES)}")
        fmt: Format = "csv" if query.get("format") == "csv" else "json"
        with Repository(self.settings.db_path) as repo:
            text = export_text(list(repo.iter_records(storage_name(source))), fmt)
        stamp = datetime.now(UTC).strftime("%Y%m%d")
        return Response(
            HTTPStatus.OK,
            text.encode("utf-8"),
            "text/csv; charset=utf-8" if fmt == "csv" else "application/json; charset=utf-8",
            {"Content-Disposition": f'attachment; filename="{source}-{stamp}.{fmt}"'},
        )

    def _network_slot(self) -> _Slot:
        if not self._network.acquire(blocking=False):
            raise Busy("A scrape is running. Search again when it finishes.")
        return _Slot(self._network)


class _Slot:
    """`with` block that releases an already-acquired lock."""

    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock

    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


def _price(row: dict[str, Any]) -> Decimal:
    try:
        return Decimal(str(row.get("price", "0")))
    except InvalidOperation:
        return Decimal(0)


def _sorted(rows: list[dict[str, Any]], source: str, sort: str) -> list[dict[str, Any]]:
    if source == "books":
        keys: dict[str, Callable[[dict[str, Any]], Any]] = {
            "title": lambda r: str(r.get("title", "")).casefold(),
            "price": _price,
            "-price": _price,
            "-rating": lambda r: r.get("rating", 0),
        }
        if sort in keys:
            return sorted(rows, key=keys[sort], reverse=sort.startswith("-"))
    if source == "arxiv" and sort != "oldest":
        return sorted(rows, key=lambda r: str(r.get("published", "")), reverse=True)
    if source == "quotes" and sort == "author":
        return sorted(rows, key=lambda r: str(r.get("author", {}).get("name", "")))
    return rows


# ---------------- HTTP plumbing ----------------


class UiServer(ThreadingHTTPServer):
    """Threading: the page can poll /api/job while a scrape is running."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], app: WebApp) -> None:
        super().__init__(address, RequestHandler)
        self.app = app


class RequestHandler(BaseHTTPRequestHandler):
    server: UiServer
    server_version = "WebScraperUI/1.0"

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        response = self._build_response(method)
        self.send_response(response.status)
        headers = {
            "Content-Type": response.content_type,
            "Content-Length": str(len(response.body)),
            "Cache-Control": "no-store",
            **SECURITY_HEADERS,
            **response.headers,
        }
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(response.body)

    def _build_response(self, method: str) -> Response:
        if not self.server.app.host_allowed(self.headers.get("Host", "")):
            return error_response(HTTPStatus.FORBIDDEN, "Host not allowed")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return error_response(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
        if length < 0 or length > MAX_BODY_BYTES:
            return error_response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body too large")
        body = self.rfile.read(length) if length else b""
        return self.server.app.dispatch(
            method, self.path, body, self.headers.get("Content-Type", "")
        )

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib's name)
        logger.debug("%s - %s", self.address_string(), format % args)


def run_server(settings: Settings, port: int = 8800, *, open_browser: bool = True) -> None:
    app = WebApp(settings)
    server = UiServer(("127.0.0.1", port), app)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Web Scraper UI running at {url}  (Ctrl+C to stop)")
    print(f"Database: {settings.db_path}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
        app.close()
