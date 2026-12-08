"""Monthly report: month sequences, per-category trends and note keyword tracking."""

import json
from datetime import date
from pathlib import Path

import pytest

from expense_tracker.cli import main
from expense_tracker.errors import ValidationError
from expense_tracker.models import Category, Kind, Transaction
from expense_tracker.reports import month_sequence, monthly_trends, note_matches
from expense_tracker.service import ExpenseService
from expense_tracker.web.server import WebApp


def test_month_sequence_crosses_year_boundary() -> None:
    assert month_sequence("2026-02", 3) == ["2025-12", "2026-01", "2026-02"]
    assert len(month_sequence("2026-12", 12)) == 12
    with pytest.raises(ValidationError):
        month_sequence("0001-02", 5)


@pytest.mark.parametrize(
    ("note", "expected"),
    [("Tea", True), ("Morning tea", True), ("tea + biscuit", True), ("Team lunch", False),
     ("steam iron", False), ("", False)],
)  # fmt: skip
def test_note_matches_whole_words_only(note: str, expected: bool) -> None:
    tx = Transaction(Kind.EXPENSE, 100, Category.FOOD, date(2026, 12, 1), note)
    assert note_matches(tx, "tea") is expected


def test_monthly_trends_fill_empty_months_with_zero() -> None:
    txs = [
        Transaction(Kind.EXPENSE, 2500, Category.FOOD, date(2026, 12, 3), "Tea"),
        Transaction(Kind.EXPENSE, 9000, Category.FOOD, date(2026, 12, 4), "Team lunch"),
        Transaction(Kind.INCOME, 260000, Category.SCRAP_BUSINESS, date(2026, 12, 18)),
        Transaction(Kind.EXPENSE, 3000, Category.FOOD, date(2026, 10, 20), "evening tea"),
    ]
    nov, dec = monthly_trends(txs, ["2026-11", "2026-12"], keyword="tea")
    assert nov.by_category == {} and nov.keyword_count == 0  # October row is outside the range
    assert dec.by_category == {Category.FOOD: 11500, Category.SCRAP_BUSINESS: 260000}
    assert (dec.keyword_expense_paise, dec.keyword_count) == (2500, 1)


def test_service_trends_and_validation(service: ExpenseService) -> None:
    service.add("income", "50000", "salary", "2026-11-01")
    service.add("income", "2600", "scrap business", "2026-12-18")
    service.add("expense", "18000", "rent", "2026-12-03")
    trends = service.trends("2026-12", 2)
    assert [t.month for t in trends] == ["2026-11", "2026-12"]
    assert trends[0].by_category == {Category.SALARY: 5_000_000}
    assert trends[1].by_category[Category.RENT] == 1_800_000
    with pytest.raises(ValidationError):
        service.trends("2026-12", 0)
    with pytest.raises(ValidationError):
        service.trends("2026-12", 12, "x" * 51)


def test_trends_api(db_path: Path) -> None:
    app = WebApp(db_path, today=lambda: date(2026, 12, 5))
    body = json.dumps({"kind": "expense", "amount": "25", "category": "food", "note": "Tea"})
    app.dispatch("POST", "/api/transactions", body.encode(), "application/json")
    data = json.loads(app.dispatch("GET", "/api/trends?end=2026-12&months=3&q=tea").body)
    assert [m["month"] for m in data["months"]] == ["2026-10", "2026-11", "2026-12"]
    assert data["months"][-1]["by_category"] == {"food": 2500}
    assert data["months"][-1]["keyword_expense_paise"] == 2500
    assert app.dispatch("GET", "/api/trends?months=abc").status == 400


def test_cli_trend_command(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = ["--db", str(db_path)]
    main([*db, "add", "expense", "18000", "rent", "--date", "2026-12-03"])
    main([*db, "add", "expense", "30", "food", "--date", "2026-11-20", "--note", "evening tea"])
    capsys.readouterr()
    assert main([*db, "trend", "--category", "rent", "--to", "2026-12", "--months", "2"]) == 0
    out = capsys.readouterr().out
    assert "Rent (expense)" in out and "█" in out and "₹18,000.00" in out
    assert main([*db, "trend", "--keyword", "tea", "--to", "2026-12", "--months", "2"]) == 0
    assert "Total ₹30.00" in capsys.readouterr().out
