"""Storage interface + the in-memory version (PostgreSQL lives in sql_repository.py).

TransactionRepository is a Protocol: a list of methods any storage must have.
The service only talks to this interface, so swapping InMemory -> PostgreSQL in M2
changes one line in the app setup and nothing in the service or the routes.

    service --> TransactionRepository (Protocol)
                   ├── InMemoryTransactionRepository   (M1, tests)
                   └── SqlTransactionRepository        (M2, PostgreSQL)
"""

import threading
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol

from expense_api.domain import Category, Kind


@dataclass(frozen=True, slots=True)
class TransactionRecord:
    """A stored transaction: plain data, no HTTP or Pydantic in sight."""

    id: int
    kind: Kind
    category: Category
    amount_paise: int
    occurred_on: date
    note: str


@dataclass(frozen=True, slots=True)
class NewTransaction:
    kind: Kind
    category: Category
    amount_paise: int
    occurred_on: date
    note: str


class TransactionRepository(Protocol):
    def add(self, new: NewTransaction) -> TransactionRecord: ...
    def get(self, transaction_id: int) -> TransactionRecord | None: ...
    def list(self, *, limit: int, offset: int) -> tuple[list[TransactionRecord], int]: ...
    def save(self, record: TransactionRecord) -> TransactionRecord | None:
        """Overwrite an existing row. None if it no longer exists (deleted meanwhile)."""
        ...

    def delete(self, transaction_id: int) -> bool: ...
    def ping(self) -> bool:
        """Is the storage reachable? Used by /health."""
        ...


class InMemoryTransactionRepository:
    """A dict in RAM. Fast and simple; everything is lost when the server stops.

    The lock matters: FastAPI runs plain `def` endpoints in a thread pool, so two
    requests can touch the dict at the same moment.
    """

    def __init__(self) -> None:
        self._rows: dict[int, TransactionRecord] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, new: NewTransaction) -> TransactionRecord:
        with self._lock:
            record = TransactionRecord(self._next_id, new.kind, new.category,
                                       new.amount_paise, new.occurred_on, new.note)  # fmt: skip
            self._rows[record.id] = record
            self._next_id += 1
            return record

    def get(self, transaction_id: int) -> TransactionRecord | None:
        return self._rows.get(transaction_id)

    def list(self, *, limit: int, offset: int) -> tuple[list[TransactionRecord], int]:
        """Newest first (date, then id). Returns (one page, total count)."""
        with self._lock:
            rows = sorted(self._rows.values(), key=lambda r: (r.occurred_on, r.id), reverse=True)
        return rows[offset : offset + limit], len(rows)

    def save(self, record: TransactionRecord) -> TransactionRecord | None:
        with self._lock:
            if record.id not in self._rows:
                return None
            self._rows[record.id] = replace(record)
            return record

    def delete(self, transaction_id: int) -> bool:
        with self._lock:
            return self._rows.pop(transaction_id, None) is not None

    def ping(self) -> bool:
        return True
