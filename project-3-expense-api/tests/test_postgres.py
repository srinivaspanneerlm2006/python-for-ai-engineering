"""M2: what only a real database gives us, checked against the Docker PostgreSQL.

- data survives an app restart (the whole point of M2)
- the database itself refuses bad rows (CHECK constraints), even if our code had a bug
- migrations go down and up cleanly
- many requests at once get unique ids (no lock needed: PostgreSQL does it)
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from conftest import migrate, scratch_database
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.config import Settings
from expense_api.domain import Category, Kind
from expense_api.main import create_app
from expense_api.repository import NewTransaction, TransactionFilter, TransactionSort
from expense_api.sql_repository import SqlTransactionRepository, postgres_storage

pytestmark = pytest.mark.postgres

TEA = {"kind": "expense", "amount": "15.50", "category": "food", "occurred_on": "2026-12-01"}


def test_data_survives_an_app_restart(pg_sessions: sessionmaker[Session]) -> None:
    with TestClient(create_app(postgres_storage(pg_sessions))) as first:
        created = first.post("/transactions", json=TEA).json()
    # "restart": a brand-new app object, new repository, same database
    with TestClient(create_app(postgres_storage(pg_sessions))) as second:
        again = second.get(f"/transactions/{created['id']}")
    assert again.status_code == 200
    assert again.json() == created


@pytest.mark.parametrize(
    ("kind", "category", "paise"),
    [
        ("expense", "salary", 100),  # salary is income-only
        ("income", "food", 100),  # food is expense-only
        ("loan", "other", 100),  # unknown kind
        ("expense", "food", 0),  # amount must be > 0
        ("expense", "food", -5),
    ],
)
def test_database_refuses_bad_rows_directly(
    pg_sessions: sessionmaker[Session], kind: str, category: str, paise: int
) -> None:
    """Skip the API entirely and write raw SQL: the CHECK constraints still say no."""
    with pytest.raises(IntegrityError), pg_sessions.begin() as session:
        session.execute(
            text(
                "INSERT INTO transactions (kind, category, amount_paise, occurred_on)"
                " VALUES (:kind, :category, :paise, '2026-12-01')"
            ),
            {"kind": kind, "category": category, "paise": paise},
        )


def test_amounts_are_exact_integers_in_the_database(pg_sessions: sessionmaker[Session]) -> None:
    with TestClient(create_app(postgres_storage(pg_sessions))) as client:
        for amount in ["0.10", "0.20"]:
            client.post("/transactions", json={**TEA, "amount": amount})
    with pg_sessions() as session:
        total = session.scalar(text("SELECT SUM(amount_paise) FROM transactions"))
    assert total == 30  # 0.10 + 0.20 = exactly 0.30, no float error


def test_update_of_a_deleted_row_is_none(pg_sessions: sessionmaker[Session]) -> None:
    repo = SqlTransactionRepository(pg_sessions)
    record = repo.add(NewTransaction(Kind.EXPENSE, Category.FOOD, 1550, date(2026, 12, 1), ""))
    assert repo.delete(record.id)
    assert repo.save(record) is None


def test_budgets_table_refuses_bad_rows(pg_sessions: sessionmaker[Session]) -> None:
    bad = [
        ("2026-12-01", "salary", 100),  # income category: budgets limit spending
        ("2026-12-15", "food", 100),  # month must be stored as the 1st
        ("2026-12-01", "food", 0),  # limit must be > 0
    ]
    for month, category, limit in bad:
        with pytest.raises(IntegrityError), pg_sessions.begin() as session:
            session.execute(
                text("INSERT INTO budgets (month, category, limit_paise) VALUES (:m, :c, :l)"),
                {"m": month, "c": category, "l": limit},
            )


def test_parallel_creates_get_unique_ids(pg_sessions: sessionmaker[Session]) -> None:
    repo = SqlTransactionRepository(pg_sessions)
    new = NewTransaction(Kind.EXPENSE, Category.FOOD, 100, date(2026, 12, 1), "")
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: repo.add(new).id, range(40)))
    assert len(set(ids)) == 40
    assert repo.search(TransactionFilter(), sort=TransactionSort.NEWEST, limit=1, offset=0)[1] == 40


def test_migrations_go_down_and_up(pg_engine: Engine) -> None:
    database = scratch_database(Settings())
    migrate(database, "base", down=True)
    assert {"transactions", "budgets"}.isdisjoint(inspect(pg_engine).get_table_names())
    migrate(database)
    assert {"transactions", "budgets"} <= set(inspect(pg_engine).get_table_names())


def test_health_is_503_when_the_database_is_down() -> None:
    # Nothing listens on port 1, so every connection is refused at once.
    settings = Settings(postgres_port=1, postgres_password="x", expense_api_storage="postgres")
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "storage": "postgres", "database": "unreachable"}
