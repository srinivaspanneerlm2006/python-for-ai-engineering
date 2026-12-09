"""Shared fixtures: every API test runs TWICE, once per storage.

    repo["memory"]    InMemoryTransactionRepository (always runs)
    repo["postgres"]  SqlTransactionRepository on the Docker PostgreSQL, using a separate
                      database `<POSTGRES_DB>_test`, so your real data is never touched.
                      Skipped when Docker is down or .env has no password.

Same tests, both storages: this PROVES the repository swap did not change behaviour.
"""

from argparse import Namespace
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.config import Settings
from expense_api.db import make_engine
from expense_api.main import create_app
from expense_api.repository import InMemoryTransactionRepository, TransactionRepository
from expense_api.sql_repository import SqlTransactionRepository


def scratch_database(settings: Settings) -> str:
    return f"{settings.postgres_db}_test"


def migrate(database: str, revision: str = "head", *, down: bool = False) -> None:
    """Run Alembic in-process, like `alembic -x db=<database> upgrade head`."""
    config = Config("alembic.ini")
    config.cmd_opts = Namespace(x=[f"db={database}"])
    if down:
        command.downgrade(config, revision)
    else:
        command.upgrade(config, revision)


@pytest.fixture(scope="session")
def pg_engine() -> Iterator[Engine]:
    """Create the test database once, migrate it to the latest version."""
    settings = Settings()
    try:
        admin = make_engine(settings.database_url())
        with admin.connect() as conn:
            conn.execute(text("SELECT 1"))
    except (RuntimeError, OperationalError) as error:
        pytest.skip(f"PostgreSQL not available ({type(error).__name__}): docker compose up -d")
    name = scratch_database(settings)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{name}"'))  # name comes from our settings
    admin.dispose()
    migrate(name)
    engine = make_engine(settings.database_url(name))
    yield engine
    engine.dispose()


@pytest.fixture
def pg_sessions(pg_engine: Engine) -> sessionmaker[Session]:
    """Empty table before each test; RESTART IDENTITY makes ids start at 1 again."""
    with pg_engine.begin() as conn:
        conn.execute(text("TRUNCATE transactions RESTART IDENTITY"))
    return sessionmaker(pg_engine, expire_on_commit=False)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def repo(request: pytest.FixtureRequest) -> TransactionRepository:
    if request.param == "memory":
        return InMemoryTransactionRepository()
    sessions: sessionmaker[Session] = request.getfixturevalue("pg_sessions")
    return SqlTransactionRepository(sessions)


@pytest.fixture
def client(repo: TransactionRepository) -> Iterator[TestClient]:
    with TestClient(create_app(repository=repo)) as test_client:
        yield test_client
