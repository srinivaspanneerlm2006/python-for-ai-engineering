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
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from expense_api.domain import MAX_NOTE_LENGTH, Category, Kind

# Money arrives as a decimal: "125.50" (string, recommended) or 125.5 (JSON number).
# > 0, at most 2 decimal places, at most 13 digits before the point.
Amount = Annotated[
    Decimal,
    Field(gt=0, max_digits=15, decimal_places=2, examples=["125.50"]),
]
Note = Annotated[str, Field(max_length=MAX_NOTE_LENGTH, examples=["tea with friends"])]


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


class Health(BaseModel):
    status: str = Field(examples=["ok"])
    storage: str = Field(examples=["postgres"])
    database: str = Field(examples=["ok"])
