"""M5: request ids and logs. Every request gets an id and exactly one log line,
and secrets never reach the logs."""

import io
import json
import logging
from collections.abc import Iterator

import pytest
from conftest import PASSWORD, new_app
from fastapi import APIRouter
from fastapi.testclient import TestClient

from expense_api.logging_config import JsonFormatter, RequestIdFilter, configure_logging

TEA = {"kind": "expense", "amount": "15.50", "category": "food"}


@pytest.fixture
def logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    """caplog, plus the filter that stamps request ids (our real handler has it too)."""
    stamp = RequestIdFilter()
    caplog.handler.addFilter(stamp)
    caplog.set_level(logging.INFO, logger="expense_api")
    yield caplog
    caplog.handler.removeFilter(stamp)


def request_lines(logs: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in logs.records if r.name == "expense_api.requests"]


def test_every_response_has_a_request_id(client: TestClient) -> None:
    first = client.get("/health").headers["x-request-id"]
    second = client.get("/health").headers["x-request-id"]
    assert len(first) == 32 and first != second


def test_a_safe_incoming_id_is_kept(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "phone-app.42"})
    assert response.headers["x-request-id"] == "phone-app.42"


@pytest.mark.parametrize("sent", ["has space", "a" * 65, "x\r\nERROR fake line", ""])
def test_an_unsafe_incoming_id_is_replaced(client: TestClient, sent: str) -> None:
    response = client.get("/health", headers={"X-Request-ID": sent})
    assert response.headers["x-request-id"] != sent and len(response.headers["x-request-id"]) == 32


def test_one_log_line_per_request_with_the_facts(
    client: TestClient, logs: pytest.LogCaptureFixture
) -> None:
    response = client.post("/transactions", json=TEA)
    [line] = request_lines(logs)
    assert line.getMessage().startswith("POST /transactions -> 201")
    assert line.levelname == "INFO"
    assert line.status == 201 and line.method == "POST"  # type: ignore[attr-defined]
    assert line.user_id == 1  # type: ignore[attr-defined]
    assert line.request_id == response.headers["x-request-id"]  # type: ignore[attr-defined]
    assert line.duration_ms >= 0  # type: ignore[attr-defined]


def test_anonymous_and_failed_requests_are_logged_too(
    anon: TestClient, logs: pytest.LogCaptureFixture
) -> None:
    anon.get("/transactions")
    [line] = request_lines(logs)
    assert line.status == 401 and line.user_id is None  # type: ignore[attr-defined]


def test_secrets_never_reach_the_logs(anon: TestClient, logs: pytest.LogCaptureFixture) -> None:
    logs.set_level(logging.DEBUG, logger="expense_api")
    anon.post("/auth/register", json={"email": "sri@example.com", "password": PASSWORD})
    token = anon.post(
        "/auth/token", data={"username": "sri@example.com", "password": PASSWORD}
    ).json()["access_token"]
    anon.get("/transactions", params={"q": "private search"},
             headers={"Authorization": f"Bearer {token}"})  # fmt: skip
    text = logs.text + " ".join(str(vars(r)) for r in logs.records)
    for secret in (PASSWORD, token, "private search", "sri@example.com"):
        assert secret not in text


def test_a_crash_shows_its_request_id(logs: pytest.LogCaptureFixture) -> None:
    app = new_app()
    boom = APIRouter()

    @boom.get("/boom")
    def explode() -> None:
        raise RuntimeError("kaboom")

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom", headers={"X-Request-ID": "support-123"})
    assert response.status_code == 500
    assert response.headers["x-request-id"] == "support-123"
    assert "support-123" in response.json()["detail"]
    crash = [r for r in logs.records if r.name == "expense_api.api.problems"]
    assert crash and crash[0].request_id == "support-123"  # type: ignore[attr-defined]
    assert "kaboom" in logs.text
    [line] = request_lines(logs)
    assert line.status == 500 and line.levelname == "ERROR"  # type: ignore[attr-defined]


def test_json_lines_are_machine_readable() -> None:
    record = logging.LogRecord("expense_api.requests", logging.INFO, __file__, 1,
                               "GET %s -> %s", ("/health", 200), None)  # fmt: skip
    record.request_id = "abc"
    record.status = 200
    line = json.loads(JsonFormatter().format(record))
    assert line["message"] == "GET /health -> 200" and line["status"] == 200
    assert line["request_id"] == "abc" and line["level"] == "INFO"
    assert line["time"].endswith("+00:00")


def test_json_lines_carry_the_traceback() -> None:
    try:
        raise ValueError("bad")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "oops", (), sys.exc_info())
    assert "ValueError: bad" in json.loads(JsonFormatter().format(record))["exception"]


def test_configure_logging_twice_does_not_double_lines() -> None:
    logger = logging.getLogger("expense_api")
    saved = (logger.handlers[:], logger.level, logger.propagate)
    try:
        configure_logging("INFO", "json")
        configure_logging("INFO", "json")
        assert len(logger.handlers) == 1
        stream = io.StringIO()
        logger.handlers[0].setStream(stream)  # type: ignore[attr-defined]
        logging.getLogger("expense_api.test").info("hello")
        assert json.loads(stream.getvalue())["message"] == "hello"
    finally:
        logger.handlers, logger.level, logger.propagate = saved[0], saved[1], saved[2]
