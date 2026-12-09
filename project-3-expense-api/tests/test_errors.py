"""M3: every error, from every source, has the same problem+json shape."""

from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from expense_api.main import create_app
from expense_api.repository import memory_storage

PROBLEM_KEYS = {"type", "title", "status", "detail"}


@pytest.mark.parametrize(
    ("method", "path", "body", "status", "type_"),
    [
        ("get", "/transactions/99", None, 404, "/problems/not-found"),
        ("post", "/transactions", {"kind": "loan"}, 422, "/problems/validation-error"),
        ("post", "/transactions",
         {"kind": "expense", "amount": "5", "category": "salary"}, 422, "/problems/rule-violation"),
        ("get", "/no-such-page", None, 404, "about:blank"),
        ("put", "/transactions", None, 405, "about:blank"),
    ],
)  # fmt: skip
def test_one_shape_for_every_error(
    client: TestClient, method: str, path: str, body: Any, status: int, type_: str
) -> None:
    response = client.request(method, path, json=body)
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert problem.keys() >= PROBLEM_KEYS
    assert problem["status"] == status and problem["type"] == type_


def test_405_keeps_the_allow_header(client: TestClient) -> None:
    response = client.put("/transactions")
    assert "POST" in response.headers["allow"]
    assert response.json()["title"] == "Method Not Allowed"


def test_validation_lists_every_bad_field(client: TestClient) -> None:
    response = client.post("/transactions", json={"kind": "loan", "amount": "-1"})
    problem = response.json()
    assert problem["detail"] == "3 fields are invalid"
    assert {e["field"] for e in problem["errors"]} == {"body.kind", "body.amount", "body.category"}


def test_bad_json_is_a_validation_problem(client: TestClient) -> None:
    response = client.post(
        "/transactions", content=b'{"kind": ', headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["type"] == "/problems/validation-error"


def test_crash_is_500_without_internal_details(caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(memory_storage())
    boom = APIRouter()

    @boom.get("/boom")
    def explode() -> None:
        raise RuntimeError("password=hunter2 in SELECT * FROM secrets")

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom")
    assert response.status_code == 500
    assert response.json()["type"] == "/problems/internal-error"
    assert "hunter2" not in response.text and "SELECT" not in response.text
    assert "hunter2" in caplog.text  # but WE can see it in the logs


def test_docs_describe_the_problem_shape(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "Problem" in schema["components"]["schemas"]
    responses = schema["paths"]["/transactions/{transaction_id}"]["get"]["responses"]
    assert {"404", "422"} <= responses.keys()
