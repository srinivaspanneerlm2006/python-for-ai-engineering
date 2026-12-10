"""Shared fixtures.

PostgreSQL tests use a separate database `<POSTGRES_DB>_test` (created and migrated
once per run), so your real data is never touched. Docker down -> those tests are
skipped on a laptop; with REQUIRE_POSTGRES=1 (CI) they FAIL instead.
"""

import os
from argparse import Namespace
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.config import Settings
from doc_assistant.db import make_engine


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
    settings = Settings()
    try:
        admin = make_engine(settings.database_url())
        with admin.connect() as conn:
            conn.execute(text("SELECT 1"))
    except (RuntimeError, OperationalError) as error:
        reason = f"PostgreSQL not available ({type(error).__name__}): docker compose up -d"
        if os.environ.get("REQUIRE_POSTGRES") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    name = scratch_database(settings)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
            conn.execute(text(f'CREATE DATABASE "{name}"'))  # name comes from our settings
        # TEST DATABASE ONLY: faster commits; losing test data in a crash does not matter.
        conn.execute(text(f'ALTER DATABASE "{name}" SET synchronous_commit = off'))
    admin.dispose()
    migrate(name)
    engine = make_engine(settings.database_url(name))
    yield engine
    engine.dispose()


@pytest.fixture
def pg_sessions(pg_engine: Engine) -> sessionmaker[Session]:
    """Empty tables before each test (chunks go with their documents: ON DELETE CASCADE)."""
    with pg_engine.begin() as conn:
        conn.execute(text("DELETE FROM documents"))
        conn.execute(text("DELETE FROM usage"))
    return sessionmaker(pg_engine, expire_on_commit=False)
