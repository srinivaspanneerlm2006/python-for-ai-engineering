"""API schemas: the exact shape of JSON going IN (requests) and OUT (responses).

FastAPI reads these Pydantic models to:
  1. validate every request body -> a 422 error that names the bad field, automatically
  2. convert JSON text into typed Python objects (str -> Decimal, "2026-12-09" -> date)
  3. filter responses: only fields in the response model are sent (no accidental leaks)
  4. write the OpenAPI documentation you see at /docs

Why separate In and Out models?
  TransactionCreate  what a client may SEND   (no id: the server assigns it)
  TransactionUpdate  what a client may CHANGE (every field optional)
  TransactionOut     what the server RETURNS  (id, amount as text AND as paise)

M3 adds: TransactionQuery (the ?filters of a list), budgets, the monthly summary,
and Problem: the ONE shape every error response has.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    model_validator,
)

from expense_api.domain import MAX_NOTE_LENGTH, MONTH_PATTERN, Category, Kind, paise_to_text
from expense_api.repository import TransactionSort

# Money arrives as a decimal: "125.50" (string, recommended) or 125.5 (JSON number).
# > 0, at most 2 decimal places, at most 13 digits before the point.
Amount = Annotated[
    Decimal,
    Field(gt=0, max_digits=15, decimal_places=2, examples=["125.50"]),
]
Note = Annotated[str, Field(max_length=MAX_NOTE_LENGTH, examples=["tea with friends"])]


def _check_month(text: str) -> str:
    # A plain `pattern=` would report "should match pattern '^\d{4}-...'": correct, but
    # unreadable for the person using the API. This says it in words.
    if not re.fullmatch(MONTH_PATTERN, text):
        raise ValueError("must be a month like 2026-12 (YYYY-MM)")
    return text


Month = Annotated[str, AfterValidator(_check_month), Field(examples=["2026-12"])]


class StrictModel(BaseModel):
    # extra="forbid": {"amout": 5} (a typo) is an error, not silently ignored
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TransactionCreate(StrictModel):
    kind: Kind
    amount: Amount
    category: Category
    occurred_on: date = Field(default_factory=date.today, examples=["2026-12-09"])
    note: Note = ""


class TransactionUpdate(StrictModel):
    """PATCH body: send only the fields you want to change."""

    kind: Kind | None = None
    amount: Amount | None = None
    category: Category | None = None
    occurred_on: date | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def no_explicit_nulls(self) -> Self:
        # Leaving a field out = "do not change it". Sending null is not allowed:
        # it would mean "erase" and every field here is required on a transaction.
        nulls = [name for name in self.model_fields_set if getattr(self, name) is None]
        if nulls:
            raise ValueError(f"fields cannot be null: {', '.join(sorted(nulls))}")
        return self


class TransactionOut(BaseModel):
    id: int
    kind: Kind
    category: Category
    amount: str = Field(examples=["125.50"])  # text: exact, safe for every JSON client
    amount_paise: int = Field(examples=[12550])
    occurred_on: date
    note: str


class TransactionQuery(StrictModel):
    """The query string of GET /transactions, as ONE validated model.

    /transactions?kind=expense&category=food&month=2026-12&q=tea&sort=-amount&limit=10

    extra="forbid" (from StrictModel): a typo like ?categry=food is a 422, not a filter
    that is silently ignored and returns everything.
    """

    limit: int = Field(20, ge=1, le=100, description="Page size")
    offset: int = Field(0, ge=0, description="Rows to skip: 0, 20, 40, ...")
    kind: Kind | None = None
    category: Category | None = None
    month: Month | None = Field(None, description="Only this month (not with start/end)")
    start: date | None = Field(None, description="From this day, inclusive")
    end: date | None = Field(None, description="Up to this day, inclusive")
    q: str | None = Field(None, min_length=1, max_length=100, description="Text in the note")
    sort: TransactionSort = Field(
        TransactionSort.NEWEST, description="'-' = descending: -occurred_on, -amount, ..."
    )

    @model_validator(mode="after")
    def dates_make_sense(self) -> Self:
        if self.month is not None and (self.start is not None or self.end is not None):
            raise ValueError("use either month or start/end, not both")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class TransactionPage(BaseModel):
    """One page of a list. `total` lets a client draw "page 2 of 7"."""

    items: list[TransactionOut]
    total: int
    limit: int
    offset: int


class CategoryOut(BaseModel):
    value: Category
    label: str
    applies_to: str = Field(examples=["expense"])


MIN_PASSWORD, MAX_PASSWORD = 8, 128


def _check_password(password: SecretStr) -> SecretStr:
    # Max length too: hashing a 10 MB "password" would tie up the server (a cheap DoS).
    length = len(password.get_secret_value())
    if length < MIN_PASSWORD:
        raise ValueError(f"must be at least {MIN_PASSWORD} characters")
    if length > MAX_PASSWORD:
        raise ValueError(f"must be at most {MAX_PASSWORD} characters")
    return password


# SecretStr: if this object is ever printed or logged, it shows '**********'.
Password = Annotated[SecretStr, AfterValidator(_check_password)]


class UserCreate(StrictModel):
    email: EmailStr = Field(examples=["sri@example.com"])
    password: Password = Field(examples=["a long passphrase"])


class UserOut(BaseModel):
    """Never includes the password hash: response models decide what leaves the server."""

    id: int
    email: str


class Token(BaseModel):
    """The OAuth2 "password flow" answer. Send it back as `Authorization: Bearer <token>`."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(examples=[1800], description="Seconds until the token expires")


class Money(BaseModel):
    """Every money value in reports: exact text + integer paise. May be negative."""

    amount: str = Field(examples=["2340.00"])
    amount_paise: int = Field(examples=[234000])

    @classmethod
    def of(cls, paise: int) -> Self:
        return cls(amount=paise_to_text(paise), amount_paise=paise)


class BudgetIn(StrictModel):
    limit: Amount


class BudgetOut(BaseModel):
    month: Month
    category: Category
    limit: Money
    spent: Money  # expenses in this category and month
    remaining: Money  # negative when over budget
    percent_used: int = Field(examples=[78])
    exceeded: bool


class CategoryTotalOut(BaseModel):
    category: Category
    total: Money
    count: int


class MonthSummary(BaseModel):
    month: Month
    income: Money
    expense: Money
    balance: Money  # income - expense
    transaction_count: int
    income_by_category: list[CategoryTotalOut]  # biggest first
    expense_by_category: list[CategoryTotalOut]  # biggest first
    budgets: list[BudgetOut]


class FieldError(BaseModel):
    field: str = Field(examples=["body.amount"])
    message: str = Field(examples=["Input should be greater than 0"])


class Problem(BaseModel):
    """Every error response looks like this (RFC 9457 "Problem Details for HTTP APIs").

    {"type": "/problems/validation-error", "title": "Your request has invalid fields",
     "status": 422, "detail": "1 field is invalid", "errors": [{"field": ..., "message": ...}]}

    Clients check `type` (stable, for code) and show `detail` (for people).
    """

    type: str = Field(examples=["/problems/not-found"])
    title: str = Field(examples=["Not found"])
    status: int = Field(examples=[404])
    detail: str = Field(examples=["Transaction 99 not found"])
    errors: list[FieldError] | None = None  # only for validation errors


class Health(BaseModel):
    status: str = Field(examples=["ok"])
    storage: str = Field(examples=["postgres"])
    database: str = Field(examples=["ok"])
