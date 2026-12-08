import pytest

from expense_tracker.errors import NotFoundError, ValidationError
from expense_tracker.models import Category
from expense_tracker.service import ExpenseService


def test_add_uses_injected_today_when_date_blank(service: ExpenseService) -> None:
    tx = service.add("expense", "10", "food")
    assert tx.occurred_on.isoformat() == "2026-12-05"


def test_invalid_input_saves_nothing(service: ExpenseService) -> None:
    with pytest.raises(ValidationError):
        service.add("expense", "-10", "food")
    assert service.transactions() == []


def test_edit_changes_only_given_fields(sample: ExpenseService) -> None:
    before = sample.repository.get(4)
    after = sample.edit(4, amount="150", note="team lunch")
    assert (after.amount_paise, after.note) == (15000, "team lunch")
    assert (after.category, after.occurred_on) == (before.category, before.occurred_on)
    assert sample.repository.get(4) == after


def test_edit_requires_a_change_and_existing_id(sample: ExpenseService) -> None:
    with pytest.raises(ValidationError, match="Nothing to change"):
        sample.edit(1)
    with pytest.raises(NotFoundError):
        sample.edit(99, amount="5")


def test_transactions_filters(sample: ExpenseService) -> None:
    assert len(sample.transactions(month="2026-12")) == 4
    assert len(sample.transactions(kind="income")) == 2
    assert len(sample.transactions(category="food", start="2026-12-01")) == 1
    with pytest.raises(ValidationError):
        sample.transactions(month="2026-12", start="2026-12-01")
    with pytest.raises(ValidationError):
        sample.transactions(start="2026-12-31", end="2026-12-01")


def test_month_report_with_budget(sample: ExpenseService) -> None:
    sample.set_budget("food", "100")  # defaults to the current month (2026-12)
    report = sample.month_report()
    assert report.month == "2026-12"
    assert report.summary.expense_paise == 12050 + 7950 + 1_500_000
    assert next(iter(report.spending_by_category)) is Category.RENT
    (food_budget,) = report.budgets
    assert food_budget.exceeded and food_budget.remaining_paise == -2050


def test_monthly_overview(sample: ExpenseService) -> None:
    assert list(sample.monthly_overview()) == ["2026-11", "2026-12"]
    assert sample.monthly_overview(2025) == {}
