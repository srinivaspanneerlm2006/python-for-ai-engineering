"""M2: what only a real database gives us, checked against the Docker PostgreSQL.

- data survives an app restart (the whole point of M2)
- the database itself refuses bad rows (CHECK constraints), even if our code had a bug
- migrations go down and up cleanly
- many requests at once get unique ids (no lock needed: PostgreSQL does it)
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from conftest import TEST_SETTINGS, migrate, new_app, scratch_database, sign_up_and_log_in
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.config import Settings
from expense_api.domain import Category, Kind
from expense_api.main import create_app
from expense_api.repository import NewTransaction, TransactionFilter, TransactionSort
from expense_api.sql_repository import SqlTransactionRepository, SqlUserRepository, postgres_storage

pytestmark = pytest.mark.postgres


@pytest.fixture
def owner(pg_sessions: sessionmaker[Session]) -> int:
    """A user to own the rows these low-level tests insert."""
    user = SqlUserRepository(pg_sessions).add("owner@example.com", "not-a-real-hash")
    assert user is not None
    return user.id


TEA = {"kind": "expense", "amount": "15.50", "category": "food", "occurred_on": "2026-12-01"}


def test_data_survives_an_app_restart(pg_sessions: sessionmaker[Session]) -> None:
    with TestClient(new_app(postgres_storage(pg_sessions))) as first:
        token = sign_up_and_log_in(first, "sri@example.com")
        created = first.post("/transactions", json=TEA).json()
    # "restart": a brand-new app object, new repository, same database, same JWT_SECRET,
    # so the token from before the restart still works.
    with TestClient(new_app(postgres_storage(pg_sessions))) as second:
        second.headers["Authorization"] = f"Bearer {token}"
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
    pg_sessions: sessionmaker[Session], owner: int, kind: str, category: str, paise: int
) -> None:
    """Skip the API entirely and write raw SQL: the CHECK constraints still say no."""
    with pytest.raises(IntegrityError), pg_sessions.begin() as session:
        session.execute(
            text(
                "INSERT INTO transactions (user_id, kind, category, amount_paise, occurred_on)"
                " VALUES (:owner, :kind, :category, :paise, '2026-12-01')"
            ),
            {"owner": owner, "kind": kind, "category": category, "paise": paise},
        )


def test_amounts_are_exact_integers_in_the_database(pg_sessions: sessionmaker[Session]) -> None:
    with TestClient(new_app(postgres_storage(pg_sessions))) as client:
        sign_up_and_log_in(client, "sri@example.com")
        for amount in ["0.10", "0.20"]:
            client.post("/transactions", json={**TEA, "amount": amount})
    with pg_sessions() as session:
        total = session.scalar(text("SELECT SUM(amount_paise) FROM transactions"))
    assert total == 30  # 0.10 + 0.20 = exactly 0.30, no float error


def test_update_of_a_deleted_row_is_none(pg_sessions: sessionmaker[Session], owner: int) -> None:
    repo = SqlTransactionRepository(pg_sessions)
    new = NewTransaction(owner, Kind.EXPENSE, Category.FOOD, 1550, date(2026, 12, 1), "")
    record = repo.add(new)
    assert repo.delete(owner, record.id)
    assert repo.save(record) is None


def test_budgets_table_refuses_bad_rows(pg_sessions: sessionmaker[Session], owner: int) -> None:
    bad = [
        ("2026-12-01", "salary", 100),  # income category: budgets limit spending
        ("2026-12-15", "food", 100),  # month must be stored as the 1st
        ("2026-12-01", "food", 0),  # limit must be > 0
    ]
    for month, category, limit in bad:
        with pytest.raises(IntegrityError), pg_sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO budgets (user_id, month, category, limit_paise)"
                    " VALUES (:u, :m, :c, :l)"
                ),
                {"u": owner, "m": month, "c": category, "l": limit},
            )


def test_parallel_creates_get_unique_ids(pg_sessions: sessionmaker[Session], owner: int) -> None:
    repo = SqlTransactionRepository(pg_sessions)
    new = NewTransaction(owner, Kind.EXPENSE, Category.FOOD, 100, date(2026, 12, 1), "")
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: repo.add(new).id, range(40)))
    assert len(set(ids)) == 40
    page = repo.search(owner, TransactionFilter(), sort=TransactionSort.NEWEST, limit=1, offset=0)
    assert page[1] == 40


def test_migrations_go_down_and_up(pg_engine: Engine) -> None:
    database = scratch_database(Settings())
    migrate(database, "base", down=True)
    assert {"transactions", "budgets", "users"}.isdisjoint(inspect(pg_engine).get_table_names())
    migrate(database)
    assert {"transactions", "budgets", "users"} <= set(inspect(pg_engine).get_table_names())


def test_health_is_503_when_the_database_is_down() -> None:
    # Nothing listens on port 1, so every connection is refused at once.
    settings = TEST_SETTINGS.model_copy(
        update={"postgres_port": 1, "postgres_password": SecretStr("x")}
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "storage": "postgres", "database": "unreachable"}


def test_deleting_a_user_deletes_their_data(pg_sessions: sessionmaker[Session]) -> None:
    """ON DELETE CASCADE: no transaction or budget is ever left without an owner."""
    with TestClient(new_app(postgres_storage(pg_sessions))) as client:
        sign_up_and_log_in(client, "sri@example.com")
        client.post("/transactions", json=TEA)
        client.put("/budgets/2026-12/food", json={"limit": "100"})
    with pg_sessions.begin() as session:
        session.execute(text("DELETE FROM users WHERE email = 'sri@example.com'"))
        left = session.scalar(
            text("SELECT (SELECT count(*) FROM transactions) + (SELECT count(*) FROM budgets)")
        )
    assert left == 0


def test_rows_need_an_existing_owner(pg_sessions: sessionmaker[Session]) -> None:
    with pytest.raises(IntegrityError), pg_sessions.begin() as session:
        session.execute(
            text(
                "INSERT INTO transactions (user_id, kind, category, amount_paise, occurred_on)"
                " VALUES (999, 'expense', 'food', 100, '2026-12-01')"
            )
        )


def test_migration_refuses_rows_without_owner(pg_engine: Engine) -> None:
    """Upgrading a pre-M4 database that already holds data stops with a clear message."""
    database = scratch_database(Settings())
    migrate(database, "448b2b8d193f", down=True)  # back to M3: no users table
    with pg_engine.begin() as conn:
        conn.execute(text("INSERT INTO transactions (kind, category, amount_paise, occurred_on)"
                          " VALUES ('expense', 'food', 100, '2026-12-01')"))  # fmt: skip
    with pytest.raises(RuntimeError, match="have no owner"):
        migrate(database)
    with pg_engine.begin() as conn:
        conn.execute(text("TRUNCATE transactions"))
    migrate(database)
    assert "users" in inspect(pg_engine).get_table_names()
