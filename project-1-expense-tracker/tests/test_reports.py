from datetime import date

from expense_tracker.models import Budget, Category, Kind, Transaction
from expense_tracker.reports import (
    Summary,
    budget_status,
    by_category,
    by_month,
    month_bounds,
    summarize,
)


def t(kind: Kind, paise: int, category: Category, day: date) -> Transaction:
    return Transaction(kind, paise, category, day)


DATA = [
    t(Kind.INCOME, 10_000, Category.SALARY, date(2026, 1, 31)),
    t(Kind.EXPENSE, 300, Category.FOOD, date(2026, 1, 31)),
    t(Kind.EXPENSE, 700, Category.RENT, date(2026, 2, 1)),
    t(Kind.EXPENSE, 200, Category.FOOD, date(2026, 2, 28)),
]


def test_empty_input_gives_zero_totals() -> None:
    assert summarize([]) == Summary(0, 0)
    assert summarize([]).balance_paise == 0
    assert by_category([]) == {}
    assert by_month([]) == {}


def test_summary_and_balance() -> None:
    s = summarize(DATA)
    assert (s.income_paise, s.expense_paise, s.balance_paise) == (10_000, 1_200, 8_800)


def test_by_category_sorted_biggest_first() -> None:
    assert list(by_category(DATA).items()) == [(Category.RENT, 700), (Category.FOOD, 500)]


def test_by_month_splits_on_month_boundary() -> None:
    months = by_month(DATA)
    assert list(months) == ["2026-01", "2026-02"]
    assert months["2026-01"] == Summary(10_000, 300)
    assert months["2026-02"] == Summary(0, 900)


def test_month_bounds_handles_leap_years() -> None:
    assert month_bounds("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))
    assert month_bounds("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert month_bounds("2026-12")[1] == date(2026, 12, 31)


def test_budget_status_remaining_and_exceeded() -> None:
    budgets = [Budget(Category.FOOD, "2026-02", 150), Budget(Category.RENT, "2026-02", 1000)]
    food, rent = budget_status(budgets, DATA)
    assert (food.spent_paise, food.remaining_paise, food.exceeded) == (200, -50, True)
    assert food.percent_used == 133
    assert (rent.spent_paise, rent.remaining_paise, rent.exceeded) == (700, 300, False)
