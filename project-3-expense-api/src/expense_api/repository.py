"""Storage interfaces + the in-memory versions (PostgreSQL lives in sql_repository.py).

A Protocol is a list of methods any storage must have. Services only talk to these
interfaces, so the in-memory and PostgreSQL versions are interchangeable:

    Storage ─┬─ users:        UserRepository         (M4)
             ├─ transactions: TransactionRepository
             └─ budgets:      BudgetRepository

M4 rule, enforced by the method signatures: EVERY read or write of transactions and
budgets takes the owner's user_id. There is no method that could return someone
else's data, so a route cannot "forget" the check.
"""

import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
from typing import Protocol

from expense_api.domain import Category, Kind


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: int
    email: str  # lower-case
    password_hash: str


@dataclass(frozen=True, slots=True)
class TransactionRecord:
    """A stored transaction: plain data, no HTTP or Pydantic in sight."""

    id: int
    user_id: int  # the owner
    kind: Kind
    category: Category
    amount_paise: int
    occurred_on: date
    note: str


@dataclass(frozen=True, slots=True)
class NewTransaction:
    user_id: int
    kind: Kind
    category: Category
    amount_paise: int
    occurred_on: date
    note: str


@dataclass(frozen=True, slots=True)
class TransactionFilter:
    """Which transactions to list. None = no limit on that field.

    Dates are a half-open range: start <= occurred_on < end.
    `text` matches inside the note, ignoring upper/lower case.
    """

    kind: Kind | None = None
    category: Category | None = None
    start: date | None = None
    end: date | None = None
    text: str | None = None


class TransactionSort(StrEnum):
    """'-' = descending (biggest / newest first). Ties are broken by id, same direction."""

    NEWEST = "-occurred_on"
    OLDEST = "occurred_on"
    LARGEST = "-amount"
    SMALLEST = "amount"


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    """SUM and COUNT for one (kind, category) pair in a date range."""

    kind: Kind
    category: Category
    total_paise: int
    count: int


@dataclass(frozen=True, slots=True)
class BudgetRecord:
    user_id: int
    month: date  # always the 1st of the month
    category: Category
    limit_paise: int


class UserRepository(Protocol):
    def add(self, email: str, password_hash: str) -> UserRecord | None:
        """Create a user. None if the email is already registered."""
        ...

    def get(self, user_id: int) -> UserRecord | None: ...
    def by_email(self, email: str) -> UserRecord | None: ...


class TransactionRepository(Protocol):
    def add(self, new: NewTransaction) -> TransactionRecord: ...
    def get(self, user_id: int, transaction_id: int) -> TransactionRecord | None:
        """None if it does not exist OR belongs to someone else: the caller cannot tell."""
        ...

    def search(
        self,
        user_id: int,
        where: TransactionFilter,
        *,
        sort: TransactionSort,
        limit: int,
        offset: int,
    ) -> tuple[list[TransactionRecord], int]:
        """(one page, total number of rows matching `where`)."""
        ...

    def totals(self, user_id: int, start: date, end: date) -> list[CategoryTotal]:
        """Sum per (kind, category) for start <= occurred_on < end."""
        ...

    def save(self, record: TransactionRecord) -> TransactionRecord | None:
        """Overwrite the row with this id AND owner. None if there is no such row."""
        ...

    def delete(self, user_id: int, transaction_id: int) -> bool: ...
    def ping(self) -> bool:
        """Is the storage reachable? Used by /health."""
        ...


class BudgetRepository(Protocol):
    def put(self, budget: BudgetRecord) -> bool:
        """Create or replace the (user, month, category) budget. True if it was created."""
        ...

    def for_month(self, user_id: int, month: date) -> list[BudgetRecord]:
        """Budgets of one user and month, ordered by category."""
        ...

    def delete(self, user_id: int, month: date, category: Category) -> bool: ...


@dataclass(frozen=True, slots=True)
class Storage:
    """Everything the app stores, in one box, so the app gets ONE thing to plug in."""

    name: str  # "memory" or "postgres", shown by /health
    users: UserRepository
    transactions: TransactionRepository
    budgets: BudgetRepository


# ---------------- in-memory versions ----------------


class InMemoryUserRepository:
    def __init__(self) -> None:
        self._rows: dict[int, UserRecord] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, email: str, password_hash: str) -> UserRecord | None:
        with self._lock:  # check + insert must be one step, or two sign-ups could both pass
            if any(u.email == email for u in self._rows.values()):
                return None
            user = UserRecord(self._next_id, email, password_hash)
            self._rows[user.id] = user
            self._next_id += 1
            return user

    def get(self, user_id: int) -> UserRecord | None:
        return self._rows.get(user_id)

    def by_email(self, email: str) -> UserRecord | None:
        with self._lock:
            return next((u for u in self._rows.values() if u.email == email), None)


def _matches(record: TransactionRecord, user_id: int, where: TransactionFilter) -> bool:
    return (
        record.user_id == user_id
        and (where.kind is None or record.kind is where.kind)
        and (where.category is None or record.category is where.category)
        and (where.start is None or record.occurred_on >= where.start)
        and (where.end is None or record.occurred_on < where.end)
        and (where.text is None or where.text.casefold() in record.note.casefold())
    )


def _by_date(r: TransactionRecord) -> tuple[int, int]:
    return (r.occurred_on.toordinal(), r.id)  # toordinal: the date as a day number


def _by_amount(r: TransactionRecord) -> tuple[int, int]:
    return (r.amount_paise, r.id)


SORT_KEYS: dict[TransactionSort, Callable[[TransactionRecord], tuple[int, int]]] = {
    TransactionSort.NEWEST: _by_date,
    TransactionSort.OLDEST: _by_date,
    TransactionSort.LARGEST: _by_amount,
    TransactionSort.SMALLEST: _by_amount,
}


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
            record = TransactionRecord(self._next_id, new.user_id, new.kind, new.category,
                                       new.amount_paise, new.occurred_on, new.note)  # fmt: skip
            self._rows[record.id] = record
            self._next_id += 1
            return record

    def get(self, user_id: int, transaction_id: int) -> TransactionRecord | None:
        record = self._rows.get(transaction_id)
        return record if record is not None and record.user_id == user_id else None

    def search(
        self,
        user_id: int,
        where: TransactionFilter,
        *,
        sort: TransactionSort,
        limit: int,
        offset: int,
    ) -> tuple[list[TransactionRecord], int]:
        with self._lock:
            rows = [r for r in self._rows.values() if _matches(r, user_id, where)]
        rows.sort(key=SORT_KEYS[sort], reverse=sort.value.startswith("-"))
        return rows[offset : offset + limit], len(rows)

    def totals(self, user_id: int, start: date, end: date) -> list[CategoryTotal]:
        sums: defaultdict[tuple[Kind, Category], list[int]] = defaultdict(lambda: [0, 0])
        with self._lock:
            rows = [r for r in self._rows.values() if r.user_id == user_id]
        for r in rows:
            if start <= r.occurred_on < end:
                pair = sums[(r.kind, r.category)]
                pair[0] += r.amount_paise
                pair[1] += 1
        return [CategoryTotal(k, c, total, n) for (k, c), (total, n) in sums.items()]

    def save(self, record: TransactionRecord) -> TransactionRecord | None:
        with self._lock:
            current = self._rows.get(record.id)
            if current is None or current.user_id != record.user_id:
                return None
            self._rows[record.id] = replace(record)
            return record

    def delete(self, user_id: int, transaction_id: int) -> bool:
        with self._lock:
            current = self._rows.get(transaction_id)
            if current is None or current.user_id != user_id:
                return False
            del self._rows[transaction_id]
            return True

    def ping(self) -> bool:
        return True


class InMemoryBudgetRepository:
    def __init__(self) -> None:
        self._rows: dict[tuple[int, date, Category], BudgetRecord] = {}
        self._lock = threading.Lock()

    def put(self, budget: BudgetRecord) -> bool:
        key = (budget.user_id, budget.month, budget.category)
        with self._lock:
            created = key not in self._rows
            self._rows[key] = budget
            return created

    def for_month(self, user_id: int, month: date) -> list[BudgetRecord]:
        with self._lock:
            rows = [b for b in self._rows.values() if b.user_id == user_id and b.month == month]
        return sorted(rows, key=lambda b: b.category.value)

    def delete(self, user_id: int, month: date, category: Category) -> bool:
        with self._lock:
            return self._rows.pop((user_id, month, category), None) is not None


def memory_storage() -> Storage:
    return Storage(
        "memory",
        InMemoryUserRepository(),
        InMemoryTransactionRepository(),
        InMemoryBudgetRepository(),
    )
