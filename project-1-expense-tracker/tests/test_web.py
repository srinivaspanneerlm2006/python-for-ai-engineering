"""Web UI tests. Most call WebApp.dispatch() directly (no network needed);
one starts the real HTTP server on a free port to test the full stack."""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from expense_tracker.web.server import UiServer, WebApp

TODAY = date(2026, 12, 5)


@pytest.fixture
def app(db_path: Path) -> WebApp:
    return WebApp(db_path, today=lambda: TODAY)


def call(app: WebApp, method: str, path: str, body: object = None) -> tuple[int, object]:
    raw = json.dumps(body).encode() if body is not None else b""
    response = app.dispatch(method, path, raw, "application/json")
    data = json.loads(response.body) if response.body and "json" in response.content_type else None
    return response.status, data


def test_static_page_is_served(app: WebApp) -> None:
    response = app.dispatch("GET", "/")
    assert response.status == 200 and b"Expense Tracker" in response.body
    assert app.dispatch("GET", "/app.js").content_type.startswith("text/javascript")


def test_path_traversal_is_impossible(app: WebApp) -> None:
    assert app.dispatch("GET", "/../pyproject.toml").status == 404
    assert app.dispatch("GET", "/static/../../etc/passwd").status == 404


def test_create_list_edit_delete_flow(app: WebApp) -> None:
    status, tx = call(
        app,
        "POST",
        "/api/transactions",
        {"kind": "expense", "amount": "120.50", "category": "food", "note": "lunch"},
    )
    assert status == 201 and tx == {
        "id": 1, "date": "2026-12-05", "kind": "expense", "category": "food",
        "amount_paise": 12050, "note": "lunch",
    }  # fmt: skip
    status, data = call(app, "GET", "/api/transactions?month=2026-12")
    assert status == 200 and len(data["transactions"]) == 1  # type: ignore[index]

    status, tx = call(app, "PATCH", "/api/transactions/1", {"amount": 99})
    assert status == 200 and tx["amount_paise"] == 9900  # type: ignore[index]
    assert call(app, "DELETE", "/api/transactions/1")[0] == 204
    assert call(app, "DELETE", "/api/transactions/1")[0] == 404


def test_validation_errors_become_400_with_message(app: WebApp) -> None:
    status, data = call(
        app, "POST", "/api/transactions", {"kind": "expense", "amount": "-5", "category": "food"}
    )
    assert status == 400 and "greater than zero" in data["error"]  # type: ignore[index]
    status, data = call(app, "POST", "/api/transactions", {"kind": "expense"})
    assert status == 400 and "'amount' is required" in data["error"]  # type: ignore[index]
    assert (
        call(app, "POST", "/api/transactions", {"kind": True, "amount": 1, "category": "food"})[0]
        == 400
    )
    assert call(app, "GET", "/api/monthly?year=abc")[0] == 400


def test_bad_requests(app: WebApp) -> None:
    assert app.dispatch("POST", "/api/transactions", b"{", "application/json").status == 400
    assert app.dispatch("POST", "/api/transactions", b"[]", "application/json").status == 400
    # A cross-site HTML form can only send form encodings, not JSON -> rejected.
    form = app.dispatch(
        "POST", "/api/transactions", b"kind=expense", "application/x-www-form-urlencoded"
    )
    assert form.status == 400
    assert app.dispatch("GET", "/api/nope").status == 404
    wrong_method = app.dispatch("PUT", "/api/transactions/1")
    assert wrong_method.status == 405 and "PATCH" in wrong_method.headers["Allow"]


def test_summary_budget_monthly_and_export(app: WebApp) -> None:
    call(app, "POST", "/api/transactions", {"kind": "income", "amount": 1000, "category": "salary"})
    call(app, "POST", "/api/transactions", {"kind": "expense", "amount": 300, "category": "food"})
    assert call(app, "POST", "/api/budgets", {"category": "food", "amount": 200})[0] == 201

    status, summary = call(app, "GET", "/api/summary?month=2026-12")
    assert status == 200
    assert summary["balance_paise"] == 70000  # type: ignore[index]
    assert summary["income_by_category"] == [{"category": "salary", "paise": 100000}]  # type: ignore[index]
    assert summary["by_category"] == [{"category": "food", "paise": 30000}]  # type: ignore[index]
    (budget,) = summary["budgets"]  # type: ignore[index]
    assert budget["exceeded"] is True and budget["percent_used"] == 150

    status, monthly = call(app, "GET", "/api/monthly?year=2026")
    assert monthly == {"months": [{"month": "2026-12", "income_paise": 100000,
                                   "expense_paise": 30000, "balance_paise": 70000}]}  # fmt: skip

    export = app.dispatch("GET", "/api/export.csv")
    assert export.status == 200 and "attachment" in export.headers["Content-Disposition"]
    assert export.body.decode().splitlines()[0] == "date,kind,category,amount,note"


@pytest.mark.parametrize(
    ("host", "allowed"),
    [("127.0.0.1:8765", True), ("localhost:8765", True), ("[::1]:8765", True),
     ("localhost", True), ("evil.example.com:8765", False), ("127.0.0.1.evil.com", False)],
)  # fmt: skip
def test_host_header_check(host: str, allowed: bool) -> None:
    assert WebApp.host_allowed(host) is allowed


@pytest.fixture
def live_server(app: WebApp) -> Iterator[str]:
    server = UiServer(("127.0.0.1", 0), app)  # port 0 = let the OS pick a free port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_real_http_round_trip(live_server: str) -> None:
    request = urllib.request.Request(
        f"{live_server}/api/transactions",
        data=json.dumps({"kind": "expense", "amount": "5", "category": "food"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request) as response:
        assert response.status == 201
        assert "default-src 'self'" in response.headers["Content-Security-Policy"]

    bad_host = urllib.request.Request(f"{live_server}/api/meta", headers={"Host": "evil.com"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(bad_host)
    assert exc.value.code == 403
