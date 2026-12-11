"""The agent's tools, end to end on the real Project 3 app."""

from datetime import date
from typing import Any

import httpx
import pytest
from conftest import PASSWORD
from fastapi.testclient import TestClient
from pydantic import SecretStr

from automation.expense_client import ApiLoginFailed, ApiUnavailable, ExpenseClient
from automation.tools import TOOLS, call_tool, preview


def ok(api: ExpenseClient, name: str, **args: Any) -> Any:
    result = call_tool(api, name, args)
    assert result.ok, result.content
    return result.content


def error(api: ExpenseClient, name: str, **args: Any) -> str:
    result = call_tool(api, name, args)
    assert not result.ok
    return str(result.content["error"])


def test_add_find_update_delete(api: ExpenseClient) -> None:
    added = ok(api, "add_transaction", kind="expense", amount=250, category="food",
               occurred_on="2026-12-05", note="lunch")["added"]  # fmt: skip
    assert added == {"id": added["id"], "date": "2026-12-05", "kind": "expense",
                     "category": "food", "amount": "250.00", "note": "lunch"}  # fmt: skip
    found = ok(api, "find_transactions", month="2026-12", text="lunch")
    assert found["total"] == 1 and found["transactions"][0]["id"] == added["id"]
    updated = ok(api, "update_transaction", id=added["id"], amount="300")["updated"]
    assert updated["amount"] == "300.00" and updated["note"] == "lunch"  # others unchanged
    assert ok(api, "delete_transaction", id=added["id"]) == {"deleted": added["id"]}
    assert ok(api, "find_transactions", month="2026-12")["total"] == 0


def test_float_amounts_stay_exact(api: ExpenseClient) -> None:
    added = ok(api, "add_transaction", kind="expense", amount=250.1, category="food")
    assert added["added"]["amount"] == "250.10"  # not 250.0999999...
    assert added["added"]["date"] == date.today().isoformat()  # no date = today


def test_summary_budgets_and_categories(api: ExpenseClient) -> None:
    ok(api, "add_transaction", kind="income", amount=1000, category="salary",
       occurred_on="2026-11-01")  # fmt: skip
    ok(api, "add_transaction", kind="expense", amount=400, category="food",
       occurred_on="2026-11-02")  # fmt: skip
    ok(api, "set_budget", month="2026-11", category="food", limit=300)
    summary = ok(api, "month_summary", month="2026-11")
    assert (summary["income"], summary["expense"], summary["balance"]) == (
        "1000.00", "400.00", "600.00")  # fmt: skip
    assert summary["expense_by_category"] == {"food": "400.00"}
    [budget] = ok(api, "budget_status", month="2026-11")
    assert budget["exceeded"] is True and budget["percent_used"] == 133
    categories = ok(api, "list_categories")
    assert "food" in categories["expense"] and "salary" in categories["income"]
    assert "other" in categories["expense"] and "other" in categories["income"]
    assert ok(api, "remove_budget", month="2026-11", category="food")["removed"]
    assert ok(api, "budget_status", month="2026-11") == []


def test_sort_and_limit(api: ExpenseClient) -> None:
    for amount in (10, 500, 70):
        ok(api, "add_transaction", kind="expense", amount=amount, category="food",
           occurred_on="2026-10-01")  # fmt: skip
    found = ok(api, "find_transactions", month="2026-10", sort="largest", limit=2)
    assert [t["amount"] for t in found["transactions"]] == ["500.00", "70.00"]
    assert (found["total"], found["shown"]) == (3, 2)


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("transfer_money", {}, "Unknown tool 'transfer_money'. Use one of: list_categories"),
        ("add_transaction", {"kind": "expense", "amount": -5, "category": "food"},
         "amount: Input should be greater than 0"),
        ("add_transaction", {"kind": "loan", "amount": 5, "category": "food"}, "kind:"),
        ("add_transaction", {"kind": "expense", "amount": "1.234", "category": "food"},
         "amount: Decimal input should have no more than 2 decimal places"),
        ("add_transaction", {"kind": "expense", "category": "food"}, "amount: Field required"),
        ("find_transactions", {"month": "December"}, "month: must be a month like 2026-12"),
        ("find_transactions", {"mnth": "2026-12"}, "mnth: Extra inputs are not permitted"),
        ("update_transaction", {"id": 1}, "Give at least one field to change"),
    ],
)  # fmt: skip
def test_bad_calls_become_messages_the_model_can_fix(
    api: ExpenseClient, name: str, args: dict[str, Any], message: str
) -> None:
    assert message in error(api, name, **args)


def test_api_refusals_become_messages(api: ExpenseClient) -> None:
    wrong_kind = error(api, "add_transaction", kind="expense", amount=5, category="salary")
    assert wrong_kind.startswith("The Expense API refused:") and "salary" in wrong_kind
    assert "not found" in error(api, "delete_transaction", id=999).lower()


def test_one_user_cannot_touch_anothers_data(server: TestClient, api: ExpenseClient) -> None:
    mine = ok(api, "add_transaction", kind="expense", amount=5, category="food")["added"]
    other = ExpenseClient(server, "someone.else@example.com", SecretStr(PASSWORD))
    assert ok(other, "find_transactions")["total"] == 0
    assert "not found" in error(other, "delete_transaction", id=mine["id"]).lower()
    assert ok(api, "find_transactions")["total"] == 1  # still there


def test_a_refused_login_is_raised_not_given_to_the_model(server: TestClient) -> None:
    api = ExpenseClient(server, "agent@example.com", SecretStr("wrong password!!"))
    with pytest.raises(ApiLoginFailed, match="EXPENSE_API_PASSWORD"):
        call_tool(api, "month_summary", {})


def test_server_down_is_raised_not_hidden() -> None:
    api = ExpenseClient(httpx.Client(base_url="http://127.0.0.1:1", timeout=2), "a@b.c",
                        SecretStr("x" * 10))  # fmt: skip
    with pytest.raises(ApiUnavailable):
        call_tool(api, "month_summary", {})


def test_previews_describe_what_will_happen(api: ExpenseClient) -> None:
    add = {"kind": "expense", "amount": 1250.5, "category": "food", "note": "team lunch"}
    assert preview(api, "add_transaction", add) == (
        f"Add expense ₹1,250.50 · food · today ({date.today()}) · team lunch"
    )
    row = ok(api, "add_transaction", **add)["added"]
    changed = preview(api, "update_transaction", {"id": row["id"], "amount": 99})
    assert changed.startswith(f"Change expense #{row['id']}: ₹1,250.50 · food")
    assert changed.endswith("to: amount → ₹99.00")
    deleting = preview(api, "delete_transaction", {"id": row["id"]})
    assert (
        deleting.startswith(f"Delete expense #{row['id']}: ₹1,250.50") and "team lunch" in deleting
    )
    assert ok(api, "find_transactions")["total"] == 1  # previews never change anything
    assert preview(api, "set_budget", {"month": "2026-12", "category": "food", "limit": 5000}) == (
        "Set the food budget for 2026-12 to ₹5,000.00")  # fmt: skip


def test_every_write_tool_has_a_preview_and_reads_have_none() -> None:
    writes = {name for name, tool in TOOLS.items() if tool.writes}
    assert writes == {"add_transaction", "update_transaction", "delete_transaction",
                      "set_budget", "remove_budget"}  # fmt: skip
    assert all((tool.preview is not None) == tool.writes for tool in TOOLS.values())


def test_schemas_are_objects_with_described_fields() -> None:
    for tool in TOOLS.values():
        schema = tool.schema()
        assert schema["type"] == "object" and schema.get("additionalProperties") is False
    amount = TOOLS["add_transaction"].schema()["properties"]["amount"]
    assert "rupees" in str(amount)


def test_results_are_compact_json(api: ExpenseClient) -> None:
    text = call_tool(api, "budget_status", {"month": "2026-12"}).text()
    assert text == "[]"
    text = call_tool(api, "list_categories", {}).text()
    assert ", " not in text and ": " not in text


def test_rupees_format() -> None:
    from decimal import Decimal

    from automation.tools import rupees

    assert rupees(Decimal("1250.5")) == "₹1,250.50"
    assert rupees(Decimal("-50")) == "-₹50.00"  # seen live as ₹-50.00 in a digest
    assert rupees(Decimal("0")) == "₹0.00"
