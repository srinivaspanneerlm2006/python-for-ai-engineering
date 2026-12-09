"""M4: each user sees and changes ONLY their own data (memory AND PostgreSQL).

The bug these tests hunt is called IDOR, "Insecure Direct Object Reference": the API
checks THAT you are logged in, but not WHOSE row /transactions/42 is. It is one of the
most common real-world data leaks.

`client` = Sri (user 1), `other` = Amma (user 2), same app, same database.
"""

from fastapi.testclient import TestClient

TEA = {"kind": "expense", "amount": "15.50", "category": "food", "occurred_on": "2026-12-01",
       "note": "Sri's tea"}  # fmt: skip
RICE = {"kind": "expense", "amount": "800", "category": "food", "occurred_on": "2026-12-02",
        "note": "Amma's rice"}  # fmt: skip


def test_cannot_read_change_or_delete_someone_elses_transaction(
    client: TestClient, other: TestClient
) -> None:
    sri_tea = client.post("/transactions", json=TEA).json()
    url = f"/transactions/{sri_tea['id']}"
    assert other.get(url).status_code == 404
    assert other.patch(url, json={"amount": "1"}).status_code == 404
    assert other.delete(url).status_code == 404
    assert client.get(url).json() == sri_tea  # untouched


def test_someone_elses_row_looks_exactly_like_a_missing_one(
    client: TestClient, other: TestClient
) -> None:
    """403 "forbidden" would leak that id 1 exists. Same 404 as a truly missing id."""
    sri_tea = client.post("/transactions", json=TEA).json()
    theirs = other.get(f"/transactions/{sri_tea['id']}").json()
    missing = other.get("/transactions/999").json()
    assert theirs["type"] == missing["type"] == "/problems/not-found"
    assert theirs["detail"] == f"Transaction {sri_tea['id']} not found"


def test_lists_and_filters_show_only_your_own(client: TestClient, other: TestClient) -> None:
    client.post("/transactions", json=TEA)
    other.post("/transactions", json=RICE)
    assert [t["note"] for t in client.get("/transactions").json()["items"]] == ["Sri's tea"]
    amma = other.get("/transactions", params={"category": "food", "month": "2026-12"}).json()
    assert amma["total"] == 1 and amma["items"][0]["note"] == "Amma's rice"


def test_summary_counts_only_your_own(client: TestClient, other: TestClient) -> None:
    client.post("/transactions", json=TEA)
    other.post("/transactions", json=RICE)
    summary = client.get("/summary", params={"month": "2026-12"}).json()
    assert summary["expense"]["amount"] == "15.50" and summary["transaction_count"] == 1


def test_budgets_are_per_user(client: TestClient, other: TestClient) -> None:
    other.post("/transactions", json=RICE)
    # Both may have a food budget for the same month (the primary key includes user_id).
    assert client.put("/budgets/2026-12/food", json={"limit": "100"}).status_code == 201
    assert other.put("/budgets/2026-12/food", json={"limit": "2000"}).status_code == 201
    [sri] = client.get("/budgets", params={"month": "2026-12"}).json()
    [amma] = other.get("/budgets", params={"month": "2026-12"}).json()
    assert sri["limit"]["amount"] == "100.00" and sri["spent"]["amount"] == "0.00"
    assert amma["limit"]["amount"] == "2000.00" and amma["spent"]["amount"] == "800.00"


def test_deleting_your_budget_never_touches_someone_elses(
    client: TestClient, other: TestClient
) -> None:
    client.put("/budgets/2026-12/food", json={"limit": "100"})
    assert other.delete("/budgets/2026-12/food").status_code == 404  # Amma has none
    assert len(client.get("/budgets", params={"month": "2026-12"}).json()) == 1


def test_new_rows_always_belong_to_the_logged_in_user(
    client: TestClient, other: TestClient
) -> None:
    """There is no user_id field to fake: the owner comes from the token, never the body."""
    response = other.post("/transactions", json=RICE | {"user_id": 1})
    assert response.status_code == 422  # unknown field
    other.post("/transactions", json=RICE)
    assert client.get("/transactions").json()["total"] == 0
