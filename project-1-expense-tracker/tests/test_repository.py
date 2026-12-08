import sqlite3
from datetime import date
from pathlib import Path

import pytest

from expense_tracker.errors import DataFileError, NotFoundError
from expense_tracker.models import Budget, Category, Kind, Transaction
from expense_tracker.repository import SQLiteRepository, TransactionFilter


def tx(day: int = 1, amount: int = 100, category: Category = Category.FOOD) -> Transaction:
    return Transaction(Kind.EXPENSE, amount, category, date(2026, 12, day))


def test_add_assigns_id_and_get_reads_it_back(repo: SQLiteRepository) -> None:
    saved = repo.add(tx())
    assert saved.id == 1
    assert repo.get(1) == saved


def test_data_survives_closing_and_reopening(db_path: Path) -> None:
    with SQLiteRepository(db_path) as repo:
        repo.add(tx())
    with SQLiteRepository(db_path) as repo:
        assert len(repo.find()) == 1


def test_find_filters_and_sorts_by_date(repo: SQLiteRepository) -> None:
    repo.add(tx(day=3))
    repo.add(tx(day=1, category=Category.RENT))
    repo.add(tx(day=2))
    assert [t.occurred_on.day for t in repo.find()] == [1, 2, 3]
    only_food = repo.find(TransactionFilter(category=Category.FOOD))
    assert [t.occurred_on.day for t in only_food] == [2, 3]
    ranged = repo.find(TransactionFilter(start=date(2026, 12, 2), end=date(2026, 12, 2)))
    assert len(ranged) == 1


def test_update_and_delete(repo: SQLiteRepository) -> None:
    saved = repo.add(tx())
    repo.update(Transaction(Kind.INCOME, 999, Category.SALARY, date(2026, 1, 1), id=saved.id))
    assert repo.get(1).amount_paise == 999
    repo.delete(1)
    assert repo.find() == []


def test_missing_id_raises_not_found(repo: SQLiteRepository) -> None:
    with pytest.raises(NotFoundError):
        repo.get(42)
    with pytest.raises(NotFoundError):
        repo.delete(42)
    with pytest.raises(NotFoundError):
        repo.update(Transaction(Kind.EXPENSE, 1, Category.FOOD, date(2026, 1, 1), id=42))


def test_atomic_rolls_back_everything_on_error(repo: SQLiteRepository) -> None:
    with pytest.raises(RuntimeError), repo.atomic():
        repo.add(tx(day=1))
        repo.add(tx(day=2))
        raise RuntimeError("simulated crash half-way")
    assert repo.find() == []  # no partial write


def test_sql_injection_text_is_stored_as_plain_text(repo: SQLiteRepository) -> None:
    evil = "x'); DROP TABLE transactions; --"
    repo.add(Transaction(Kind.EXPENSE, 1, Category.FOOD, date(2026, 1, 1), evil))
    assert repo.find()[0].note == evil


def test_database_constraints_block_bad_rows_even_without_models(
    repo: SQLiteRepository,
) -> None:
    conn = repo._conn  # testing the DB layer directly on purpose
    insert = (
        "INSERT INTO transactions (kind, amount_paise, category, occurred_on) VALUES (?, ?, ?, ?)"
    )
    bad_rows = [
        ("expense", -5, "food", "2026-12-01"),  # CHECK amount > 0
        ("loan", 5, "food", "2026-12-01"),  # CHECK kind
        ("expense", 5, "crypto", "2026-12-01"),  # FOREIGN KEY category
        ("expense", 5, "food", "2026-02-30"),  # CHECK valid date
        ("expense", "five", "food", "2026-12-01"),  # STRICT: "five" cannot become INTEGER
    ]
    for row in bad_rows:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, row)


def test_budget_upsert(repo: SQLiteRepository) -> None:
    repo.set_budget(Budget(Category.FOOD, "2026-12", 100))
    repo.set_budget(Budget(Category.FOOD, "2026-12", 300))  # same key -> update
    repo.set_budget(Budget(Category.RENT, "2026-11", 500))
    assert repo.find_budgets("2026-12") == [Budget(Category.FOOD, "2026-12", 300)]
    assert len(repo.find_budgets()) == 2


def test_newer_schema_version_is_refused(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(DataFileError, match="newer"):
        SQLiteRepository(db_path)
