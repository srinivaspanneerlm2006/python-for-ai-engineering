"""ExpenseClient against the real Project 3 app: login, token reuse, errors, parsing."""

from datetime import date
from decimal import Decimal

import httpx
import pytest
from conftest import EMAIL, PASSWORD
from fastapi.testclient import TestClient
from pydantic import SecretStr

from automation.expense_client import (
    ApiLoginFailed,
    ApiProblem,
    ApiUnavailable,
    ExpenseClient,
    TransactionQuery,
)  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_logs_in_once_and_reuses_the_token(api: ExpenseClient) -> None:
    api.add_transaction("expense", Decimal("250"), "food", date(2026, 12, 1), "lunch")
    api.transactions(TransactionQuery())
    api.month_summary("2026-12")
    assert api.logins == 1


def test_logs_in_again_shortly_before_expiry(server: TestClient) -> None:
    clock = Clock()
    api = ExpenseClient(server, EMAIL, SecretStr(PASSWORD), clock)
    api.categories()
    clock.now = 30 * 60 - 31  # the token lasts 30 min; renewed 30 s early
    api.categories()
    assert api.logins == 1
    clock.now = 30 * 60 - 29
    api.categories()
    assert api.logins == 2


def test_a_rejected_token_triggers_one_new_login(api: ExpenseClient) -> None:
    api.categories()
    api._token = "revoked-or-garbage"  # the server says 401 to this one
    assert api.transactions(TransactionQuery()).total == 0
    assert api.logins == 2


def test_wrong_password_says_what_to_fix(server: TestClient) -> None:
    api = ExpenseClient(server, EMAIL, SecretStr("wrong password!!"))
    with pytest.raises(ApiLoginFailed) as error:
        api.categories()
    assert error.value.status == 401
    assert "EXPENSE_API_EMAIL / EXPENSE_API_PASSWORD" in str(error.value)


def test_server_down_is_api_unavailable() -> None:
    http = httpx.Client(base_url="http://127.0.0.1:1", timeout=2)
    with pytest.raises(ApiUnavailable, match="Cannot reach the Expense API at http://127.0.0.1:1"):
        ExpenseClient(http, EMAIL, SecretStr(PASSWORD)).categories()


def test_problem_details_name_the_field(api: ExpenseClient) -> None:
    with pytest.raises(ApiProblem) as error:
        api.add_transaction("expense", Decimal("10"), "salary")  # an income category
    assert error.value.status == 422
    assert "salary" in error.value.message


def test_money_and_dates_are_parsed_exactly(api: ExpenseClient) -> None:
    api.add_transaction("income", Decimal("50000"), "salary", date(2026, 12, 1))
    api.add_transaction("expense", Decimal("1234.56"), "rent", date(2026, 12, 2))
    api.set_budget("2026-12", "rent", Decimal("1000"))
    summary = api.month_summary("2026-12")
    assert (summary.income, summary.expense, summary.balance) == (
        Decimal("50000.00"), Decimal("1234.56"), Decimal("48765.44"))  # fmt: skip
    [budget] = summary.budgets
    assert budget.exceeded and budget.remaining == Decimal("-234.56")
    page = api.transactions(TransactionQuery(month="2026-12", sort="-amount"))
    assert [t.amount for t in page.items] == [Decimal("50000.00"), Decimal("1234.56")]
    assert page.items[0].occurred_on == date(2026, 12, 1)
