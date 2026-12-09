"""The whole API through HTTP, with FastAPI's TestClient (no real server).

The `client` fixture (conftest.py) runs every test here on BOTH storages:
in-memory and PostgreSQL.

TestClient sends real HTTP requests straight into the app in memory, so these tests
check exactly what a browser or mobile app would see: status codes, headers, JSON.
"""

from typing import Any

import pytest
from conftest import new_app, sign_up_and_log_in
from fastapi.testclient import TestClient

TEA = {"kind": "expense", "amount": "15.50", "category": "food",
       "occurred_on": "2026-12-01", "note": "tea"}  # fmt: skip
SALARY = {"kind": "income", "amount": "45000", "category": "salary", "occurred_on": "2026-12-05"}


def create(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/transactions", json=body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


# ---------------- happy paths ----------------


def test_health_and_docs(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["database"] == "ok"
    schema = client.get("/openapi.json").json()
    assert "/transactions/{transaction_id}" in schema["paths"]
    assert client.get("/docs").status_code == 200


def test_create_returns_201_location_and_money_both_ways(client: TestClient) -> None:
    response = client.post("/transactions", json=TEA)
    assert response.status_code == 201
    assert response.headers["location"].endswith("/transactions/1")
    assert response.json() == {
        "id": 1, "kind": "expense", "category": "food", "amount": "15.50",
        "amount_paise": 1550, "occurred_on": "2026-12-01", "note": "tea",
    }  # fmt: skip


def test_get_one_and_404(client: TestClient) -> None:
    created = create(client, TEA)
    assert client.get(f"/transactions/{created['id']}").json() == created
    missing = client.get("/transactions/99")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/problem+json"
    assert missing.json() == {"type": "/problems/not-found", "title": "Not found",
                              "status": 404, "detail": "Transaction 99 not found"}  # fmt: skip


def test_list_is_newest_first_and_paged(client: TestClient) -> None:
    create(client, TEA)  # 2026-12-01
    create(client, SALARY)  # 2026-12-05
    create(client, TEA | {"occurred_on": "2026-11-20", "note": "old tea"})
    page = client.get("/transactions", params={"limit": 2}).json()
    assert page["total"] == 3 and page["limit"] == 2 and page["offset"] == 0
    assert [t["occurred_on"] for t in page["items"]] == ["2026-12-05", "2026-12-01"]
    rest = client.get("/transactions", params={"limit": 2, "offset": 2}).json()
    assert [t["note"] for t in rest["items"]] == ["old tea"]


def test_patch_changes_only_sent_fields(client: TestClient) -> None:
    created = create(client, TEA)
    response = client.patch(f"/transactions/{created['id']}", json={"amount": "20"})
    assert response.status_code == 200
    updated = response.json()
    assert updated["amount"] == "20.00" and updated["amount_paise"] == 2000
    assert updated["note"] == "tea" and updated["category"] == "food"  # untouched


def test_delete_then_gone(client: TestClient) -> None:
    created = create(client, TEA)
    response = client.delete(f"/transactions/{created['id']}")
    assert response.status_code == 204 and response.content == b""
    assert client.get(f"/transactions/{created['id']}").status_code == 404
    assert client.delete(f"/transactions/{created['id']}").status_code == 404


def test_categories_by_kind(client: TestClient) -> None:
    income = {c["value"] for c in client.get("/categories", params={"kind": "income"}).json()}
    assert "salary" in income and "other" in income and "food" not in income
    everything = client.get("/categories").json()
    assert {"value": "export_business", "label": "export business",
            "applies_to": "income"} in everything  # fmt: skip


def test_date_defaults_to_today(client: TestClient) -> None:
    from datetime import date

    created = create(client, {"kind": "expense", "amount": "10", "category": "food"})
    assert created["occurred_on"] == date.today().isoformat()


# ---------------- validation: 422 with the field name ----------------


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"amount": "0"}, "amount"),
        ({"amount": "-5"}, "amount"),
        ({"amount": "10.123"}, "amount"),  # 3 decimal places
        ({"amount": "abc"}, "amount"),
        ({"amount": "NaN"}, "amount"),
        ({"kind": "loan"}, "kind"),
        ({"category": "pizza"}, "category"),
        ({"occurred_on": "2026-13-01"}, "occurred_on"),
        ({"note": "x" * 201}, "note"),
        ({"amout": "5"}, "amout"),  # typo in a field name: extra="forbid"
    ],
)
def test_bad_input_is_422_naming_the_field(
    client: TestClient, change: dict[str, Any], field: str
) -> None:
    response = client.post("/transactions", json=TEA | change)
    assert response.status_code == 422
    problem = response.json()
    assert problem["type"] == "/problems/validation-error"
    assert f"body.{field}" in {error["field"] for error in problem["errors"]}


def test_missing_required_field(client: TestClient) -> None:
    body = {k: v for k, v in TEA.items() if k != "kind"}
    response = client.post("/transactions", json=body)
    assert response.status_code == 422
    assert response.json()["errors"] == [{"field": "body.kind", "message": "Field required"}]


def test_wrong_category_for_kind_is_422(client: TestClient) -> None:
    response = client.post("/transactions", json=SALARY | {"kind": "expense"})
    assert response.status_code == 422
    assert response.json()["type"] == "/problems/rule-violation"
    assert "'salary' is not an expense category" in response.json()["detail"]


def test_patch_checks_the_merged_result(client: TestClient) -> None:
    created = create(client, TEA)  # expense / food
    response = client.patch(f"/transactions/{created['id']}", json={"kind": "income"})
    assert response.status_code == 422  # income / food is not allowed
    both = client.patch(
        f"/transactions/{created['id']}", json={"kind": "income", "category": "gift"}
    )
    assert both.status_code == 200 and both.json()["kind"] == "income"


def test_patch_refuses_null(client: TestClient) -> None:
    created = create(client, TEA)
    response = client.patch(f"/transactions/{created['id']}", json={"note": None})
    assert response.status_code == 422 and "cannot be null" in response.text


@pytest.mark.parametrize("path", ["/transactions/0", "/transactions/abc", "/transactions/-1"])
def test_bad_ids_are_422(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_bad_paging_is_422(client: TestClient, params: dict[str, int]) -> None:
    assert client.get("/transactions", params=params).status_code == 422


def test_amount_as_json_number_still_exact(client: TestClient) -> None:
    created = create(client, TEA | {"amount": 0.1})
    assert created["amount_paise"] == 10 and created["amount"] == "0.10"


def test_apps_do_not_share_data() -> None:
    with TestClient(new_app()) as first, TestClient(new_app()) as second:
        sign_up_and_log_in(first, "a@example.com")
        sign_up_and_log_in(second, "a@example.com")  # same email, separate app: no clash
        create(first, TEA)
        assert second.get("/transactions").json()["total"] == 0
