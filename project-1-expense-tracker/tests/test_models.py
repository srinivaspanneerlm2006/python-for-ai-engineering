from dataclasses import FrozenInstanceError, replace
from datetime import date

import pytest

from expense_tracker.errors import ValidationError
from expense_tracker.models import (
    Budget,
    Category,
    Kind,
    Transaction,
    parse_choice,
    parse_date,
    parse_month,
)

TODAY = date(2026, 12, 5)


def make(**overrides: object) -> Transaction:
    fields: dict[str, object] = {
        "kind": Kind.EXPENSE,
        "amount_paise": 100,
        "category": Category.FOOD,
        "occurred_on": TODAY,
    }
    fields.update(overrides)
    return Transaction(**fields)  # type: ignore[arg-type]


def test_from_input_cleans_and_converts_text() -> None:
    tx = Transaction.from_input("EXPENSE", "250", " Food ", "", "  lunch ", today=TODAY)
    assert tx == Transaction(Kind.EXPENSE, 25000, Category.FOOD, TODAY, "lunch")


def test_strenum_members_are_strings() -> None:
    assert Kind.INCOME == "income"
    assert parse_choice(Category, "Rent", "category") is Category.RENT


def test_unknown_category_lists_allowed_values() -> None:
    with pytest.raises(ValidationError, match="Allowed: food, transport"):
        parse_choice(Category, "gambling", "category")


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount_paise": 0},
        {"amount_paise": -5},
        {"amount_paise": 1.5},
        {"amount_paise": True},
        {"kind": "expense"},  # plain str, not Kind
        {"category": "food"},
        {"occurred_on": "2026-12-05"},
        {"note": "x" * 201},
        {"id": 0},
    ],
)
def test_transaction_rejects_invalid_fields(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make(**overrides)


def test_transaction_is_immutable_and_replace_revalidates() -> None:
    tx = make()
    with pytest.raises(FrozenInstanceError):
        tx.amount_paise = 5  # type: ignore[misc]
    assert replace(tx, amount_paise=500).amount_paise == 500
    with pytest.raises(ValidationError):
        replace(tx, amount_paise=-1)


def test_signed_amount_and_month() -> None:
    assert make(kind=Kind.INCOME, category=Category.SALARY).signed_paise == 100
    assert make(kind=Kind.EXPENSE).signed_paise == -100
    assert make(occurred_on=date(2026, 3, 9)).month == "2026-03"


def test_parse_date_blank_means_today_and_accepts_leap_day() -> None:
    assert parse_date("", TODAY) == TODAY
    assert parse_date("2028-02-29") == date(2028, 2, 29)


@pytest.mark.parametrize("text", ["2026-02-30", "2027-02-29", "05/12/2026", "tomorrow"])
def test_parse_date_rejects_invalid(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_date(text)


def test_parse_month_normalises() -> None:
    assert parse_month("2026-1") == "2026-01"
    with pytest.raises(ValidationError):
        parse_month("2026-13")


def test_budget_validation() -> None:
    assert Budget(Category.FOOD, "2026-12", 500).limit_paise == 500
    with pytest.raises(ValidationError):
        Budget(Category.FOOD, "2026-1", 500)  # must be normalised '2026-01'
    with pytest.raises(ValidationError):
        Budget(Category.FOOD, "2026-12", 0)
