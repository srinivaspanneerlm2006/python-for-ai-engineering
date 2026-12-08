"""Income and expense categories: every layer must enforce the same rule."""

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from expense_tracker.cli import main
from expense_tracker.errors import ValidationError
from expense_tracker.models import Budget, Category, Kind, Transaction, categories_for, parse_choice
from expense_tracker.repository import SCHEMA_V1, SCHEMA_VERSION, SQLiteRepository
from expense_tracker.service import ExpenseService
from expense_tracker.transfer import import_csv
from expense_tracker.web.server import WebApp

DAY = date(2026, 12, 5)


def test_income_categories_are_sources_of_money() -> None:
    income = {c.value for c in categories_for(Kind.INCOME)}
    assert {"salary", "freelance", "export_business", "scrap_business", "research_paper"} <= income
    assert "food" not in income
    expense = {c.value for c in categories_for(Kind.EXPENSE)}
    assert "food" in expense and "salary" not in expense
    assert income & expense == {"other"}  # the only shared category


@pytest.mark.parametrize("text", ["export business", "Export-Business", " export_business "])
def test_category_names_accept_spaces_and_hyphens(text: str) -> None:
    assert parse_choice(Category, text, "category") is Category.EXPORT_BUSINESS


@pytest.mark.parametrize(
    ("kind", "category"),
    [(Kind.INCOME, Category.FOOD), (Kind.INCOME, Category.RENT), (Kind.EXPENSE, Category.SALARY),
     (Kind.EXPENSE, Category.FREELANCE)],
)  # fmt: skip
def test_wrong_kind_category_combination_is_rejected(kind: Kind, category: Category) -> None:
    with pytest.raises(ValidationError, match=f"not an {kind} category"):
        Transaction(kind, 100, category, DAY)


def test_other_is_allowed_for_both() -> None:
    Transaction(Kind.INCOME, 100, Category.OTHER, DAY)
    Transaction(Kind.EXPENSE, 100, Category.OTHER, DAY)


def test_budget_only_for_expense_categories() -> None:
    with pytest.raises(ValidationError, match="income category"):
        Budget(Category.SALARY, "2026-12", 100)
    Budget(Category.OTHER, "2026-12", 100)


def test_edit_cannot_create_a_mismatch(service: ExpenseService) -> None:
    tx = service.add("expense", "100", "food", "2026-12-01")
    with pytest.raises(ValidationError, match="not an income category"):
        service.edit(tx.id or 0, kind="income")
    changed = service.edit(tx.id or 0, kind="income", category="freelance")
    assert (changed.kind, changed.category) == (Kind.INCOME, Category.FREELANCE)


def test_month_report_has_income_by_source(service: ExpenseService) -> None:
    service.add("income", "50000", "salary", "2026-12-01")
    service.add("income", "8000", "export business", "2026-12-10")
    service.add("income", "1500", "research_paper", "2026-12-15")
    report = service.month_report("2026-12")
    assert list(report.income_by_category) == [
        Category.SALARY,
        Category.EXPORT_BUSINESS,
        Category.RESEARCH_PAPER,
    ]
    assert report.spending_by_category == {}


def test_database_triggers_block_mismatch_even_with_raw_sql(repo: SQLiteRepository) -> None:
    conn = repo._conn
    with pytest.raises(sqlite3.IntegrityError, match="does not match kind"):
        conn.execute(
            "INSERT INTO transactions (kind, amount_paise, category, occurred_on)"
            " VALUES ('income', 5, 'food', '2026-12-01')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="only for expense"):
        conn.execute("INSERT INTO budgets VALUES ('salary', '2026-12', 100)")


def test_migration_from_v1_repairs_old_data(db_path: Path) -> None:
    # Build an OLD (v1) database by hand, containing data the new rules forbid.
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA_V1)
    conn.executemany(
        "INSERT INTO categories (name) VALUES (?)", [("food",), ("salary",), ("other",)]
    )
    conn.execute("INSERT INTO transactions (kind, amount_paise, category, occurred_on, note)"
                 " VALUES ('income', 500, 'food', '2026-12-01', 'old bad row')")  # fmt: skip
    conn.execute("INSERT INTO transactions (kind, amount_paise, category, occurred_on, note)"
                 " VALUES ('expense', 300, 'food', '2026-12-02', 'fine')")  # fmt: skip
    conn.execute("INSERT INTO budgets VALUES ('salary', '2026-12', 100)")
    conn.commit()
    conn.close()

    with SQLiteRepository(db_path) as repo:  # opening it runs the migration
        rows = {t.note: t.category for t in repo.find()}
        assert rows == {"old bad row": Category.OTHER, "fine": Category.FOOD}  # repaired, not lost
        assert repo.find_budgets() == []
        assert repo._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION

    with SQLiteRepository(db_path) as repo:  # reopening is harmless (idempotent)
        assert len(repo.find()) == 2


def test_csv_row_with_wrong_combination_is_reported(repo: SQLiteRepository, tmp_path: Path) -> None:
    csv_file = tmp_path / "in.csv"
    csv_file.write_text(
        "date,kind,category,amount,note\n"
        "2026-12-01,income,food,100,wrong\n"
        "2026-12-01,income,scrap business,2500,ok\n",
        encoding="utf-8",
    )
    result = import_csv(repo, csv_file)
    assert result.imported == 1
    assert "not an income category" in result.errors[0][1]


def test_cli_categories_command_and_error(
    db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--db", str(db_path), "categories"]) == 0
    out = capsys.readouterr().out
    assert "Income categories:" in out and "research_paper" in out
    assert main(["--db", str(db_path), "add", "income", "500", "food"]) == 1
    assert "not an income category" in capsys.readouterr().err


def test_web_meta_and_validation(db_path: Path) -> None:
    app = WebApp(db_path, today=lambda: DAY)
    meta = json.loads(app.dispatch("GET", "/api/meta").body)
    by_value = {c["value"]: c for c in meta["categories"]}
    assert by_value["export_business"] == {
        "value": "export_business", "label": "export business", "applies_to": "income"
    }  # fmt: skip
    body = json.dumps({"kind": "income", "amount": "5", "category": "rent"}).encode()
    response = app.dispatch("POST", "/api/transactions", body, "application/json")
    assert response.status == 400 and b"not an income category" in response.body
