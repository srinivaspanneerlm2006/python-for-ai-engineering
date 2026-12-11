"""The REAL Project 3 Expense API, in memory, inside the test process.

No Docker, no network, no copy of the API to drift out of date: the client and tools
are tested against the server code itself (a "contract test"). Starlette's TestClient IS
an httpx.Client, so ExpenseClient uses it exactly like a real HTTP connection.
"""

import os
from collections.abc import Iterator

import psycopg
import pytest
from expense_api.config import Settings as ApiSettings
from expense_api.main import create_app
from expense_api.repository import memory_storage
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import SecretStr

from automation.config import Settings
from automation.expense_client import ExpenseClient

FAST_HASHER = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),))
EMAIL, PASSWORD = "agent@example.com", "agent test passphrase"


@pytest.fixture
def server() -> Iterator[TestClient]:
    settings = ApiSettings(_env_file=None, expense_api_storage="memory",  # type: ignore[call-arg]
                           jwt_secret="test-secret-" + "x" * 40)  # fmt: skip
    app = create_app(memory_storage(), settings, FAST_HASHER)
    with TestClient(app, base_url="http://expense.test") as http:
        for email in (EMAIL, "someone.else@example.com"):
            http.post("/auth/register", json={"email": email, "password": PASSWORD})
        yield http


@pytest.fixture
def api(server: TestClient) -> ExpenseClient:
    return ExpenseClient(server, EMAIL, SecretStr(PASSWORD))


@pytest.fixture
def pg_settings() -> Iterator[Settings]:
    """A throwaway database in this project's Postgres (docker compose up -d)."""
    settings = Settings()
    try:
        admin = psycopg.connect(settings.conninfo(), autocommit=True, connect_timeout=3)
    except (RuntimeError, psycopg.OperationalError) as error:
        if os.environ.get("REQUIRE_POSTGRES"):  # CI: a missing database is a failure
            pytest.fail(f"PostgreSQL required but not available: {error}")
        pytest.skip(f"PostgreSQL not available: {error}")
    with admin:
        admin.execute("DROP DATABASE IF EXISTS automation_test WITH (FORCE)")
        admin.execute("CREATE DATABASE automation_test")
    yield settings
    with psycopg.connect(settings.conninfo(), autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS automation_test WITH (FORCE)")


class MemoryUsage:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, int, int]] = []

    def record(self, purpose: str, model: str, input_tokens: int, output_tokens: int) -> None:
        self.rows.append((purpose, model, input_tokens, output_tokens))


@pytest.fixture(autouse=True)
def usage(monkeypatch: pytest.MonkeyPatch) -> MemoryUsage:
    """CLI tests must never write to the real database: usage goes to memory."""
    from automation import cli

    sink = MemoryUsage()
    monkeypatch.setattr(cli, "usage_sink", lambda settings: sink)
    return sink
