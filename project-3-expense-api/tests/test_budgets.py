"""M3: budgets and the monthly summary (runs on memory AND PostgreSQL)."""

from datetime import date

from fastapi.testclient import TestClient


def add(client: TestClient, day: str, kind: str, category: str, amount: str) -> None:
    body = {"occurred_on": day, "kind": kind, "category": category, "amount": amount}
    assert client.post("/transactions", json=body).status_code == 201


def test_put_creates_then_replaces(client: TestClient) -> None:
    first = client.put("/budgets/2026-12/food", json={"limit": "3000"})
    assert first.status_code == 201
    again = client.put("/budgets/2026-12/food", json={"limit": "3500.50"})
    assert again.status_code == 200
    assert again.json()["limit"] == {"amount": "3500.50", "amount_paise": 350050}
    assert len(client.get("/budgets", params={"month": "2026-12"}).json()) == 1


def test_budget_shows_spending_of_that_month_only(client: TestClient) -> None:
    add(client, "2026-12-01", "expense", "food", "1000")
    add(client, "2026-12-20", "expense", "food", "1400")
    add(client, "2026-11-30", "expense", "food", "999")  # other month
    add(client, "2026-12-05", "expense", "transport", "50")  # other category
    client.put("/budgets/2026-12/food", json={"limit": "3000"})
    [food] = client.get("/budgets", params={"month": "2026-12"}).json()
    assert food == {
        "month": "2026-12", "category": "food",
        "limit": {"amount": "3000.00", "amount_paise": 300000},
        "spent": {"amount": "2400.00", "amount_paise": 240000},
        "remaining": {"amount": "600.00", "amount_paise": 60000},
        "percent_used": 80, "exceeded": False,
    }  # fmt: skip


def test_over_budget_goes_negative(client: TestClient) -> None:
    add(client, "2026-12-01", "expense", "food", "3000.01")
    [food] = [client.put("/budgets/2026-12/food", json={"limit": "3000"}).json()]
    assert food["exceeded"] is True and food["percent_used"] == 100
    assert food["remaining"] == {"amount": "-0.01", "amount_paise": -1}


def test_budget_rules(client: TestClient) -> None:
    salary = client.put("/budgets/2026-12/salary", json={"limit": "100"})
    assert salary.status_code == 422 and salary.json()["type"] == "/problems/rule-violation"
    assert client.put("/budgets/2026-12/other", json={"limit": "100"}).status_code == 201
    for bad in ["/budgets/2026-13/food", "/budgets/12-2026/food", "/budgets/2026-12/pizza"]:
        assert client.put(bad, json={"limit": "100"}).status_code == 422
    assert client.put("/budgets/2026-12/food", json={"limit": "0"}).status_code == 422
    assert client.put("/budgets/2026-12/food", json={"limt": "5"}).status_code == 422


def test_delete_budget(client: TestClient) -> None:
    client.put("/budgets/2026-12/food", json={"limit": "100"})
    assert client.delete("/budgets/2026-12/food").status_code == 204
    gone = client.delete("/budgets/2026-12/food")
    assert gone.status_code == 404 and gone.json()["detail"] == "No food budget for 2026-12"


def test_budgets_default_to_this_month(client: TestClient) -> None:
    this_month = date.today().strftime("%Y-%m")
    client.put(f"/budgets/{this_month}/bills", json={"limit": "500"})
    assert [b["month"] for b in client.get("/budgets").json()] == [this_month]


def test_month_summary(client: TestClient) -> None:
    add(client, "2026-12-01", "income", "salary", "45000")
    add(client, "2026-12-15", "income", "freelance", "5000")
    add(client, "2026-12-02", "expense", "food", "1000")
    add(client, "2026-12-31", "expense", "food", "500.50")
    add(client, "2026-12-10", "expense", "rent", "12000")
    add(client, "2027-01-01", "expense", "rent", "12000")  # next month: not counted
    client.put("/budgets/2026-12/food", json={"limit": "1200"})
    summary = client.get("/summary", params={"month": "2026-12"}).json()
    assert summary["month"] == "2026-12"
    assert summary["income"]["amount"] == "50000.00"
    assert summary["expense"]["amount"] == "13500.50"
    assert summary["balance"] == {"amount": "36499.50", "amount_paise": 3649950}
    assert summary["transaction_count"] == 5
    expense = [(c["category"], c["total"]["amount"], c["count"])
               for c in summary["expense_by_category"]]  # fmt: skip
    assert expense == [("rent", "12000.00", 1), ("food", "1500.50", 2)]  # biggest first
    assert [c["category"] for c in summary["income_by_category"]] == ["salary", "freelance"]
    [food] = summary["budgets"]
    assert food["spent"]["amount"] == "1500.50" and food["exceeded"] is True


def test_empty_month_summary_is_zeros(client: TestClient) -> None:
    summary = client.get("/summary", params={"month": "2030-02"}).json()
    assert summary["balance"] == {"amount": "0.00", "amount_paise": 0}
    assert summary["expense_by_category"] == [] and summary["budgets"] == []


def test_negative_balance(client: TestClient) -> None:
    add(client, "2026-12-01", "expense", "rent", "100.25")
    summary = client.get("/summary", params={"month": "2026-12"}).json()
    assert summary["balance"] == {"amount": "-100.25", "amount_paise": -10025}
