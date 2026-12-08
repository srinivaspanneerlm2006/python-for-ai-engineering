"""Shared pytest fixtures. pytest finds conftest.py automatically; no import needed."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from expense_tracker.repository import SQLiteRepository
from expense_tracker.service import ExpenseService

FIXED_TODAY = date(2026, 12, 5)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """tmp_path is a built-in fixture: a fresh empty folder for every test."""
    return tmp_path / "test.db"


@pytest.fixture
def repo(db_path: Path) -> Iterator[SQLiteRepository]:
    """yield-fixture: code before yield = setup, after yield = teardown."""
    with SQLiteRepository(db_path) as repository:
        yield repository


@pytest.fixture
def service(repo: SQLiteRepository) -> ExpenseService:
    return ExpenseService(repo, today=lambda: FIXED_TODAY)


@pytest.fixture
def sample(service: ExpenseService) -> ExpenseService:
    """A service that already has a few transactions in Nov and Dec 2026."""
    service.add("income", "50000", "salary", "2026-11-01")
    service.add("expense", "1200", "food", "2026-11-15", "groceries")
    service.add("income", "50000", "salary", "2026-12-01")
    service.add("expense", "120.50", "food", "2026-12-02", "lunch")
    service.add("expense", "79.50", "transport", "2026-12-03")
    service.add("expense", "15000", "rent", "2026-12-04")
    return service
