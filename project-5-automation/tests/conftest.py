"""The REAL Project 3 Expense API, in memory, inside the test process.

No Docker, no network, no copy of the API to drift out of date: the client and tools
are tested against the server code itself (a "contract test"). Starlette's TestClient IS
an httpx.Client, so ExpenseClient uses it exactly like a real HTTP connection.
"""

from collections.abc import Iterator

import pytest
from expense_api.config import Settings as ApiSettings
from expense_api.main import create_app
from expense_api.repository import memory_storage
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import SecretStr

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
