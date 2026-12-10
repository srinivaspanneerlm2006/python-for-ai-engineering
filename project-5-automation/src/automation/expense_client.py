"""A typed client for the Project 3 Expense API: the agent's hands.

    tools.py ─▶ ExpenseClient ─▶ HTTP (httpx) ─▶ Expense API ─▶ PostgreSQL
                    │
                    ├─ logs in (OAuth2 password form) and keeps the token until shortly
                    │  before it expires; on a 401 it logs in again ONCE and repeats
                    ├─ problem+json errors (RFC 9457, Project 3 M3) -> ApiProblem
                    └─ server unreachable / timeout -> ApiUnavailable

The response models here are OUR view of the API, not imports from Project 3: a client
should not depend on the server's code. tests/test_contract.py runs them against the real
Project 3 app, so a change on either side breaks a test instead of the agent.
"""

import re
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

Kind = Literal["income", "expense"]
Sort = Literal["-occurred_on", "occurred_on", "-amount", "amount"]
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
REFRESH_MARGIN_SECONDS = 30  # renew the token a little before the server says it expires


class ApiError(Exception):
    """Base class: anything that went wrong talking to the Expense API."""


class ApiUnavailable(ApiError):
    pass


class ApiProblem(ApiError):
    def __init__(self, status: int, type_: str, title: str, detail: str,
                 errors: list[dict[str, str]] | None = None) -> None:  # fmt: skip
        self.status, self.type, self.title, self.detail = status, type_, title, detail
        self.errors = errors or []
        super().__init__(self.message)

    def __str__(self) -> str:
        return self.message

    @property
    def message(self) -> str:
        """For people AND the model: what was wrong, field by field."""
        fields = "; ".join(f"{e.get('field', '?')}: {e.get('message', '')}" for e in self.errors)
        return f"{self.detail}" + (f" ({fields})" if fields else "")


class ApiLoginFailed(ApiProblem):
    """The agent's own account was refused: a setup problem for a person, not the model."""


class ApiModel(BaseModel):
    # extra="ignore": a field the server adds later must not break the client.
    model_config = ConfigDict(extra="ignore", frozen=True)


def _money(value: Any) -> Any:
    """Reports send money as {"amount": "12.50", "amount_paise": 1250}; keep the amount."""
    return value["amount"] if isinstance(value, dict) else value


class Transaction(ApiModel):
    id: int
    kind: Kind
    category: str
    amount: Decimal
    occurred_on: date
    note: str


class TransactionPage(ApiModel):
    items: list[Transaction]
    total: int


class Budget(ApiModel):
    month: str
    category: str
    limit: Decimal
    spent: Decimal
    remaining: Decimal
    percent_used: int
    exceeded: bool

    _money = field_validator("limit", "spent", "remaining", mode="before")(_money)


class CategoryTotal(ApiModel):
    category: str
    total: Decimal
    count: int

    _money = field_validator("total", mode="before")(_money)


class MonthSummary(ApiModel):
    month: str
    income: Decimal
    expense: Decimal
    balance: Decimal
    transaction_count: int
    income_by_category: list[CategoryTotal]
    expense_by_category: list[CategoryTotal]
    budgets: list[Budget]

    _money = field_validator("income", "expense", "balance", mode="before")(_money)


class Category(ApiModel):
    value: str
    label: str
    applies_to: Literal["income", "expense", "both"]


class TransactionQuery(BaseModel):
    """Filters for GET /transactions (all optional, combined with AND)."""

    month: str | None = None
    start: date | None = None
    end: date | None = None
    kind: Kind | None = None
    category: str | None = None
    q: str | None = None
    sort: Sort = "-occurred_on"
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0)


class ExpenseClient:
    def __init__(
        self, http: httpx.Client, email: str, password: SecretStr,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:  # fmt: skip
        self.http = http
        self.email = email
        self.password = password
        self.clock = clock
        self._token: str | None = None
        self._expires_at = 0.0
        self.logins = 0  # how many times we logged in (tests check the token is reused)

    # ---------- reads ----------

    def categories(self) -> list[Category]:
        return [Category.model_validate(c) for c in self._call("GET", "/categories").json()]

    def transactions(self, query: TransactionQuery) -> TransactionPage:
        params = query.model_dump(mode="json", exclude_none=True)
        return TransactionPage.model_validate(
            self._call("GET", "/transactions", params=params).json()
        )

    def transaction(self, transaction_id: int) -> Transaction:
        return Transaction.model_validate(
            self._call("GET", f"/transactions/{transaction_id}").json()
        )

    def month_summary(self, month: str | None = None) -> MonthSummary:
        params = {"month": month} if month else None
        return MonthSummary.model_validate(self._call("GET", "/summary", params=params).json())

    def budgets(self, month: str | None = None) -> list[Budget]:
        params = {"month": month} if month else None
        return [
            Budget.model_validate(b) for b in self._call("GET", "/budgets", params=params).json()
        ]

    # ---------- writes ----------

    def add_transaction(
        self, kind: Kind, amount: Decimal, category: str,
        occurred_on: date | None = None, note: str = "",
    ) -> Transaction:  # fmt: skip
        body: dict[str, Any] = {"kind": kind, "amount": str(amount), "category": category,
                                "note": note}  # fmt: skip
        if occurred_on is not None:
            body["occurred_on"] = occurred_on.isoformat()
        return Transaction.model_validate(self._call("POST", "/transactions", json=body).json())

    def update_transaction(self, transaction_id: int, changes: dict[str, Any]) -> Transaction:
        body = {k: (str(v) if isinstance(v, (Decimal, date)) else v) for k, v in changes.items()}
        return Transaction.model_validate(
            self._call("PATCH", f"/transactions/{transaction_id}", json=body).json()
        )

    def delete_transaction(self, transaction_id: int) -> None:
        self._call("DELETE", f"/transactions/{transaction_id}")

    def set_budget(self, month: str, category: str, limit: Decimal) -> Budget:
        response = self._call("PUT", f"/budgets/{month}/{category}", json={"limit": str(limit)})
        return Budget.model_validate(response.json())

    def remove_budget(self, month: str, category: str) -> None:
        self._call("DELETE", f"/budgets/{month}/{category}")

    # ---------- HTTP ----------

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in (1, 2):
            response = self._send(method, path, headers=self._auth(), **kwargs)
            if response.status_code == 401 and attempt == 1:
                self._token = None  # expired early or revoked: log in again, once
                continue
            break
        if response.is_error:
            raise _problem(response)
        return response

    def _auth(self) -> dict[str, str]:
        if self._token is None or self.clock() >= self._expires_at:
            self._login()
        return {"Authorization": f"Bearer {self._token}"}

    def _login(self) -> None:
        form = {"username": self.email, "password": self.password.get_secret_value()}
        response = self._send("POST", "/auth/token", data=form)
        if response.status_code == 401:
            raise ApiLoginFailed(401, "/problems/unauthorized", "Login failed",
                                 "The Expense API refused the agent's login (check "
                                 "EXPENSE_API_EMAIL / EXPENSE_API_PASSWORD)")  # fmt: skip
        if response.is_error:
            raise _problem(response)
        token = response.json()
        self._token = token["access_token"]
        self._expires_at = self.clock() + int(token["expires_in"]) - REFRESH_MARGIN_SECONDS
        self.logins += 1

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self.http.request(method, path, **kwargs)
        except httpx.TransportError as error:  # refused, DNS, timeout, reset...
            raise ApiUnavailable(
                f"Cannot reach the Expense API at {self.http.base_url} ({type(error).__name__})"
            ) from error


def _problem(response: httpx.Response) -> ApiProblem:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return ApiProblem(
        status=response.status_code,
        type_=str(body.get("type", "about:blank")),
        title=str(body.get("title", response.reason_phrase)),
        detail=str(body.get("detail", f"HTTP {response.status_code}")),
        errors=body.get("errors") if isinstance(body.get("errors"), list) else None,
    )


def make_http(base_url: str, timeout: float) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=timeout,
                        headers={"User-Agent": "automation-agent/0.1"})  # fmt: skip
