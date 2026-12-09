"""Shared fixtures: every API test runs TWICE, once per storage.

    storage["memory"]    in-memory repositories (always runs)
    storage["postgres"]  SQL repositories on the Docker PostgreSQL, using a separate
                      database `<POSTGRES_DB>_test`, so your real data is never touched.
                      Skipped when Docker is down or .env has no password.

Same tests, both storages: this PROVES the repository swap did not change behaviour.

M4: `client` is LOGGED IN as sri@example.com (Authorization header already set);
`anon` is the same app with no login; `other` is a second user, Amma, on the same app.
"""

from argparse import Namespace
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.config import Settings
from expense_api.db import make_engine
from expense_api.main import create_app
from expense_api.repository import Storage, memory_storage
from expense_api.sql_repository import postgres_storage

# Real Argon2id, but light: ~3 ms instead of ~110 ms per hash, so hundreds of sign-ups
# stay fast. NEVER use these numbers in production (test_auth checks the real default).
FAST_HASHER = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),))
TEST_SETTINGS = Settings(_env_file=None, jwt_secret="test-only-secret-" * 3)  # type: ignore[call-arg]
PASSWORD = "correct horse battery"


def new_app(storage: Storage | None = None, settings: Settings = TEST_SETTINGS) -> FastAPI:
    return create_app(storage or memory_storage(), settings, password_hasher=FAST_HASHER)


def sign_up_and_log_in(client: TestClient, email: str, password: str = PASSWORD) -> str:
    """Register + log in; set the client's Authorization header. Returns the token."""
    assert (
        client.post("/auth/register", json={"email": email, "password": password}).status_code
        == 201
    )
    response = client.post("/auth/token", data={"username": email, "password": password})
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return token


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
        conn.execute(text("TRUNCATE transactions, budgets, users RESTART IDENTITY"))
    return sessionmaker(pg_engine, expire_on_commit=False)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.postgres)])
def storage(request: pytest.FixtureRequest) -> Storage:
    if request.param == "memory":
        return memory_storage()
    sessions: sessionmaker[Session] = request.getfixturevalue("pg_sessions")
    return postgres_storage(sessions)


@pytest.fixture
def app(storage: Storage) -> FastAPI:
    return new_app(storage)


@pytest.fixture
def anon(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        sign_up_and_log_in(test_client, "sri@example.com")
        yield test_client


@pytest.fixture
def other(app: FastAPI, client: TestClient) -> Iterator[TestClient]:
    """A second user (registered after `client`, so ids are predictable)."""
    with TestClient(app) as test_client:
        sign_up_and_log_in(test_client, "amma@example.com")
        yield test_client
