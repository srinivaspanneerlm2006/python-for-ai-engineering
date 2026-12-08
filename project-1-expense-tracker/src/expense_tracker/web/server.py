"""Local web UI: a small JSON API + one static page, using only the standard library.

    browser (HTML/CSS/JS) --HTTP+JSON--> RequestHandler --> WebApp.dispatch()
                                                             └─> ExpenseService (same as CLI)

Why http.server and not FastAPI/Flask?  Project 1 is "standard library only".
Here you see by hand what a web framework normally does for you: routing,
reading the request body, parsing JSON, status codes, headers, error mapping.
Project 3 replaces all of this with FastAPI; compare the two then.

Security for a LOCAL app:
  - binds to 127.0.0.1 only, so other computers on the network cannot connect
  - checks the Host header, so a malicious website cannot reach it through
    "DNS rebinding"
  - write requests must be Content-Type: application/json, which a normal
    cross-site HTML <form> cannot send (basic CSRF protection)
  - strict Content-Security-Policy: the page may load scripts/styles only from itself
  - fixed list of static files, so a path like /../../etc/passwd can never be served
"""

import io
import json
import logging
import re
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from expense_tracker import gpay
from expense_tracker.errors import DataFileError, NotFoundError, ValidationError
from expense_tracker.models import Category, Kind, Transaction, parse_choice, parse_date
from expense_tracker.repository import SQLiteRepository
from expense_tracker.service import ExpenseService, ImportChoice
from expense_tracker.transfer import write_csv

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
# A few routes need bigger bodies: a statement PDF, and the reviewed rows sent back.
BODY_LIMITS = {"/api/gpay/preview": gpay.MAX_PDF_BYTES, "/api/gpay/import": 2 * 1024 * 1024}
MAX_IMPORT_ROWS = 5000
ALLOWED_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "[::1]"})
STATIC_FILES = {  # URL path -> (file name in web/static, content type)
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

Payload = dict[str, Any]
Query = dict[str, str]


@dataclass(slots=True)
class Response:
    status: int
    body: bytes = b""
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


class BadRequest(Exception):
    """Malformed HTTP request (bad JSON, wrong content type...) -> 400."""


# ---------------- JSON helpers ----------------


def json_response(data: object, status: int = HTTPStatus.OK) -> Response:
    return Response(status, json.dumps(data, ensure_ascii=False).encode("utf-8"))


def error_response(status: int, message: str) -> Response:
    return json_response({"error": message}, status)


def transaction_json(tx: Transaction) -> Payload:
    return {
        "id": tx.id,
        "date": tx.occurred_on.isoformat(),
        "kind": tx.kind.value,
        "category": tx.category.value,
        "amount_paise": tx.amount_paise,
        "note": tx.note,
    }


def statement_entry_json(entry: gpay.StatementEntry) -> Payload:
    return {
        "date": entry.occurred_on.isoformat(),
        "kind": entry.kind.value,
        "amount_paise": entry.amount_paise,
        "payee": entry.payee,
        "reference": entry.reference,
    }


def import_choice_from_json(row: Payload) -> ImportChoice:
    """Rebuild a reviewed row. Never trust the browser: every field is checked again."""
    amount = row.get("amount_paise")
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ValidationError("'amount_paise' must be a whole number")
    payee = text_field(row, "payee", required=True) or ""
    reference = text_field(row, "reference") or ""
    if not payee.strip() or len(payee) > 120:
        raise ValidationError("'payee' must be 1-120 characters")
    if not re.fullmatch(r"[A-Za-z0-9]{0,40}", reference):
        raise ValidationError("'reference' must be letters and digits only")
    date_text = text_field(row, "date", required=True) or ""
    if not date_text.strip():
        raise ValidationError("'date' is required")
    entry = gpay.StatementEntry(
        occurred_on=parse_date(date_text),
        kind=parse_choice(Kind, text_field(row, "kind", required=True) or "", "kind"),
        amount_paise=amount,
        payee=payee.strip(),
        reference=reference,
    )
    category = parse_choice(Category, text_field(row, "category", required=True) or "", "category")
    return ImportChoice(entry, category)


def text_field(payload: Payload, name: str, *, required: bool = False) -> str | None:
    """Read one field from a JSON body as text. Numbers are allowed for convenience."""
    value = payload.get(name)
    if value is None:
        if required:
            raise ValidationError(f"'{name}' is required")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise ValidationError(f"'{name}' must be text")
    return str(value)


# ---------------- the application (no sockets: easy to test) ----------------

Handler = Callable[..., Response]


class WebApp:
    def __init__(self, db_path: Path, today: Callable[[], date] = date.today) -> None:
        self.db_path = db_path
        self._today = today
        # (method, URL pattern, handler). Groups in the pattern become extra arguments.
        self._routes: list[tuple[str, re.Pattern[str], Handler]] = [
            ("GET", re.compile(r"/api/meta"), self.meta),
            ("GET", re.compile(r"/api/transactions"), self.list_transactions),
            ("POST", re.compile(r"/api/transactions"), self.create_transaction),
            ("PATCH", re.compile(r"/api/transactions/(\d{1,9})"), self.edit_transaction),
            ("DELETE", re.compile(r"/api/transactions/(\d{1,9})"), self.delete_transaction),
            ("GET", re.compile(r"/api/summary"), self.summary),
            ("GET", re.compile(r"/api/monthly"), self.monthly),
            ("POST", re.compile(r"/api/budgets"), self.set_budget),
            ("GET", re.compile(r"/api/trends"), self.trends),
            ("GET", re.compile(r"/api/export\.csv"), self.export_csv),
            ("POST", re.compile(r"/api/gpay/preview"), self.gpay_preview),
            ("POST", re.compile(r"/api/gpay/import"), self.gpay_import),
        ]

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

        query: Query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        allowed_methods: list[str] = []
        for route_method, pattern, handler in self._routes:
            match = pattern.fullmatch(url.path)
            if match is None:
                continue
            if route_method != method:
                allowed_methods.append(route_method)
                continue
            try:
                payload = (
                    self._parse_body(body, content_type, url.path)
                    if method in ("POST", "PATCH")
                    else {}
                )
                with SQLiteRepository(self.db_path) as repository:
                    service = ExpenseService(repository, today=self._today)
                    return handler(service, query, payload, *match.groups())
            except (BadRequest, ValidationError, DataFileError) as error:
                return error_response(HTTPStatus.BAD_REQUEST, str(error))
            except NotFoundError as error:
                return error_response(HTTPStatus.NOT_FOUND, str(error))
            except Exception:
                logger.exception("Unhandled error for %s %s", method, url.path)
                return error_response(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal server error")

        if allowed_methods:
            response = error_response(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")
            response.headers["Allow"] = ", ".join(sorted(set(allowed_methods)))
            return response
        return error_response(HTTPStatus.NOT_FOUND, f"No route for {url.path}")

    @staticmethod
    def _parse_body(body: bytes, content_type: str, path: str = "") -> Payload:
        media_type = content_type.split(";")[0].strip().lower()
        if path == "/api/gpay/preview":
            # The only route that takes raw bytes. 'application/pdf' is not a type an HTML
            # form can send, so a cross-site page still cannot post here (same CSRF rule).
            if media_type != "application/pdf":
                raise BadRequest("Content-Type must be application/pdf")
            return {"pdf": body}
        if media_type != "application/json":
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
        data = resources.files("expense_tracker.web").joinpath("static", name).read_bytes()
        return Response(HTTPStatus.OK, data, content_type)

    # ---------------- handlers: (service, query, payload, *url_groups) -> Response ----------------

    def meta(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        return json_response(
            {
                "kinds": [k.value for k in Kind],
                "categories": [
                    {"value": c.value, "label": c.label, "applies_to": c.applies_to}
                    for c in Category
                ],
                "today": self._today().isoformat(),
                "current_month": service.current_month(),
            }
        )

    def list_transactions(
        self, service: ExpenseService, query: Query, payload: Payload
    ) -> Response:
        txs = service.transactions(
            month=query.get("month") or None,
            kind=query.get("kind") or None,
            category=query.get("category") or None,
        )
        return json_response({"transactions": [transaction_json(tx) for tx in reversed(txs)]})

    def create_transaction(
        self, service: ExpenseService, query: Query, payload: Payload
    ) -> Response:
        tx = service.add(
            kind=text_field(payload, "kind", required=True) or "",
            amount=text_field(payload, "amount", required=True) or "",
            category=text_field(payload, "category", required=True) or "",
            date_text=text_field(payload, "date") or "",
            note=text_field(payload, "note") or "",
        )
        return json_response(transaction_json(tx), HTTPStatus.CREATED)

    def edit_transaction(
        self, service: ExpenseService, query: Query, payload: Payload, tx_id: str
    ) -> Response:
        tx = service.edit(
            int(tx_id),
            kind=text_field(payload, "kind"),
            amount=text_field(payload, "amount"),
            category=text_field(payload, "category"),
            date_text=text_field(payload, "date"),
            note=text_field(payload, "note"),
        )
        return json_response(transaction_json(tx))

    def delete_transaction(
        self, service: ExpenseService, query: Query, payload: Payload, tx_id: str
    ) -> Response:
        service.delete(int(tx_id))
        return Response(HTTPStatus.NO_CONTENT)

    def summary(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        report = service.month_report(query.get("month") or None)
        return json_response(
            {
                "month": report.month,
                "income_paise": report.summary.income_paise,
                "expense_paise": report.summary.expense_paise,
                "balance_paise": report.summary.balance_paise,
                "by_category": [
                    {"category": c.value, "paise": p}
                    for c, p in report.spending_by_category.items()
                ],
                "income_by_category": [
                    {"category": c.value, "paise": p} for c, p in report.income_by_category.items()
                ],
                "budgets": [
                    {
                        "category": b.category.value,
                        "limit_paise": b.limit_paise,
                        "spent_paise": b.spent_paise,
                        "remaining_paise": b.remaining_paise,
                        "percent_used": b.percent_used,
                        "exceeded": b.exceeded,
                    }
                    for b in report.budgets
                ],
            }
        )

    def monthly(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        year_text = query.get("year")
        if year_text is not None and not year_text.isdigit():
            raise ValidationError(f"'{year_text}' is not a valid year")
        overview = service.monthly_overview(int(year_text) if year_text else None)
        return json_response(
            {
                "months": [
                    {
                        "month": month,
                        "income_paise": s.income_paise,
                        "expense_paise": s.expense_paise,
                        "balance_paise": s.balance_paise,
                    }
                    for month, s in overview.items()
                ]
            }
        )

    def trends(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        months_text = query.get("months", "12")
        if not months_text.isdigit():
            raise ValidationError(f"'{months_text}' is not a valid number of months")
        trends = service.trends(query.get("end") or None, int(months_text), query.get("q"))
        return json_response(
            {
                "months": [
                    {
                        "month": t.month,
                        "by_category": {c.value: p for c, p in t.by_category.items()},
                        "keyword_income_paise": t.keyword_income_paise,
                        "keyword_expense_paise": t.keyword_expense_paise,
                        "keyword_count": t.keyword_count,
                    }
                    for t in trends
                ]
            }
        )

    def gpay_preview(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        preview = service.preview_gpay(payload["pdf"])
        return json_response(
            {
                "rows": [
                    {
                        **statement_entry_json(c.entry),
                        "category": c.category.value,
                        "source": c.source,
                        "duplicate": c.duplicate,
                    }
                    for c in preview.candidates
                ],
                "self_transfers": preview.self_transfers,
                "unreadable": preview.unreadable,
            }
        )

    def gpay_import(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        rows = payload.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ValidationError("'rows' must be a non-empty list")
        if len(rows) > MAX_IMPORT_ROWS:
            raise ValidationError(f"Too many rows (max {MAX_IMPORT_ROWS})")
        choices = []
        for number, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise ValidationError(f"Row {number}: must be an object")
            try:
                choices.append(import_choice_from_json(row))
            except ValidationError as error:
                raise ValidationError(f"Row {number}: {error}") from None
        result = service.import_gpay(choices, remember=payload.get("remember") is True)
        return json_response(
            {
                "imported": result.imported,
                "duplicates": result.duplicates,
                "rules_saved": result.rules_saved,
            }
        )

    def set_budget(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        budget = service.set_budget(
            category=text_field(payload, "category", required=True) or "",
            amount=text_field(payload, "amount", required=True) or "",
            month=text_field(payload, "month"),
        )
        body = {
            "category": budget.category.value,
            "month": budget.month,
            "limit_paise": budget.limit_paise,
        }
        return json_response(body, HTTPStatus.CREATED)

    def export_csv(self, service: ExpenseService, query: Query, payload: Payload) -> Response:
        buffer = io.StringIO(newline="")
        write_csv(service.transactions(), buffer)
        filename = f"expenses-{self._today().isoformat()}.csv"
        return Response(
            HTTPStatus.OK,
            buffer.getvalue().encode("utf-8"),
            "text/csv; charset=utf-8",
            {"Content-Disposition": f'attachment; filename="{filename}"'},
        )


# ---------------- HTTP plumbing ----------------


class UiServer(HTTPServer):
    def __init__(self, address: tuple[str, int], app: WebApp) -> None:
        super().__init__(address, RequestHandler)
        self.app = app


class RequestHandler(BaseHTTPRequestHandler):
    """Turns raw HTTP into a WebApp.dispatch() call and writes the Response back."""

    server: UiServer
    server_version = "ExpenseTrackerUI/1.0"

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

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
        limit = BODY_LIMITS.get(urlsplit(self.path).path, MAX_BODY_BYTES)
        if length < 0 or length > limit:
            return error_response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body too large")
        body = self.rfile.read(length) if length else b""
        return self.server.app.dispatch(
            method, self.path, body, self.headers.get("Content-Type", "")
        )

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib's name)
        logger.debug("%s - %s", self.address_string(), format % args)


def run_server(db_path: Path, port: int = 8765, *, open_browser: bool = True) -> None:
    server = UiServer(("127.0.0.1", port), WebApp(db_path))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Expense Tracker UI running at {url}  (Ctrl+C to stop)")
    logger.info("Web UI started at %s", url)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
