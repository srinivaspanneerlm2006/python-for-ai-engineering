"""Data access layer: the only module that writes SQL.

Rules followed here:
  1. Values always go through '?' placeholders, never string concatenation
     (prevents SQL injection and quoting bugs).
  2. Every write runs inside `atomic()`: all of it commits, or none of it does.
  3. The database enforces the same rules as the models (CHECK, FOREIGN KEY),
     so even a buggy caller or a manual sqlite3 session cannot store bad data.
"""

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Protocol, Self

from expense_tracker.errors import DataFileError, NotFoundError
from expense_tracker.models import Budget, Category, CategoryRule, Kind, Transaction

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3

# STRICT tables (SQLite 3.37+) reject a value whose type does not match the column.
SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY
) STRICT;

CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL CHECK (kind IN ('income', 'expense')),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    category     TEXT    NOT NULL REFERENCES categories (name),
    occurred_on  TEXT    NOT NULL CHECK (date(occurred_on) IS occurred_on),
    note         TEXT    NOT NULL DEFAULT ''
) STRICT;

CREATE INDEX IF NOT EXISTS idx_transactions_occurred_on ON transactions (occurred_on);

CREATE TABLE IF NOT EXISTS budgets (
    category    TEXT    NOT NULL REFERENCES categories (name),
    month       TEXT    NOT NULL,
    limit_paise INTEGER NOT NULL CHECK (limit_paise > 0),
    PRIMARY KEY (category, month)
) STRICT;

PRAGMA user_version = 1;
"""

# v2: every category says whether it is for income, expense or both, and the
# database itself refuses a transaction/budget whose category does not fit.
# A trigger is SQL that runs automatically BEFORE an INSERT/UPDATE;
# RAISE(ABORT, ...) cancels the statement with an IntegrityError.
V2_ADD_COLUMN = (
    "ALTER TABLE categories ADD COLUMN applies_to TEXT NOT NULL DEFAULT 'both'"
    " CHECK (applies_to IN ('income', 'expense', 'both'))"
)
V2_FIX_TRANSACTIONS = """
UPDATE transactions SET category = 'other'
WHERE (SELECT applies_to FROM categories WHERE name = transactions.category)
      NOT IN ('both', transactions.kind)
"""
V2_FIX_BUDGETS = (
    "DELETE FROM budgets"
    " WHERE category IN (SELECT name FROM categories WHERE applies_to = 'income')"
)
V2_TRIGGERS = [
    f"""
    CREATE TRIGGER IF NOT EXISTS transactions_category_kind_{event.lower()}
    BEFORE {event} ON transactions
    WHEN (SELECT applies_to FROM categories WHERE name = NEW.category) NOT IN ('both', NEW.kind)
    BEGIN
        SELECT RAISE(ABORT, 'category does not match kind (income/expense)');
    END
    """
    for event in ("INSERT", "UPDATE")
] + [
    f"""
    CREATE TRIGGER IF NOT EXISTS budgets_expense_category_{event.lower()}
    BEFORE {event} ON budgets
    WHEN (SELECT applies_to FROM categories WHERE name = NEW.category) = 'income'
    BEGIN
        SELECT RAISE(ABORT, 'budgets are only for expense categories');
    END
    """
    for event in ("INSERT", "UPDATE")
]

# v3: remembered "payee keyword -> category" choices for GPay statement imports.
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS category_rules (
    keyword  TEXT PRIMARY KEY CHECK (length(keyword) BETWEEN 1 AND 50 AND keyword = lower(keyword)),
    category TEXT NOT NULL REFERENCES categories (name)
) STRICT;
PRAGMA user_version = 3;
"""


@dataclass(frozen=True, slots=True)
class TransactionFilter:
    """Optional search conditions. None means 'do not filter on this'."""

    kind: Kind | None = None
    category: Category | None = None
    start: date | None = None  # inclusive
    end: date | None = None  # inclusive


class TransactionRepository(Protocol):
    """What the service layer needs from storage.

    A Protocol is "structural typing": any class with these methods fits,
    without inheriting from this class. A future PostgresRepository or an
    InMemoryRepository for tests would just need the same methods.
    """

    def atomic(self) -> AbstractContextManager[None]: ...
    def add(self, tx: Transaction) -> Transaction: ...
    def get(self, tx_id: int) -> Transaction: ...
    def find(self, filters: TransactionFilter | None = None) -> list[Transaction]: ...
    def update(self, tx: Transaction) -> Transaction: ...
    def delete(self, tx_id: int) -> None: ...
    def exists(self, tx: Transaction) -> bool: ...
    def set_budget(self, budget: Budget) -> None: ...
    def find_budgets(self, month: str | None = None) -> list[Budget]: ...
    def set_rule(self, rule: CategoryRule) -> None: ...
    def find_rules(self) -> list[CategoryRule]: ...
    def delete_rule(self, keyword: str) -> None: ...
    def delete_all(self) -> None: ...


class SQLiteRepository:
    """TransactionRepository backed by one SQLite file.

    Use it as a context manager so the connection is always closed:

        with SQLiteRepository(path) as repo:
            repo.add(tx)
    """

    def __init__(self, path: Path | str) -> None:
        self.path = path
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row  # rows behave like dicts: row["kind"]
        # Foreign keys are OFF by default in SQLite, per connection. Turn them on.
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._in_transaction = False
        try:
            self._migrate()
        except BaseException:
            self._conn.close()
            raise

    # ---------- connection lifecycle ----------

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Run a block as ONE database transaction.

        Success -> COMMIT. Any exception -> ROLLBACK, then the exception continues.
        Nested use joins the outer transaction, so import_csv can call add()
        many times and still get all-or-nothing behaviour.
        """
        if self._in_transaction:
            yield
            return
        self._in_transaction = True
        try:
            with self._conn:  # sqlite3: commit on success, rollback on exception
                yield
        finally:
            self._in_transaction = False

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise DataFileError(
                f"Database schema v{version} is newer than this app supports (v{SCHEMA_VERSION})"
            )
        if version < 1:
            logger.info("Creating database schema v1 in %s", self.path)
            # executescript runs many statements. Every CREATE uses IF NOT EXISTS,
            # so re-running after a crash half-way is safe (idempotent).
            self._conn.executescript(SCHEMA_V1)
        if version < 2:
            self._migrate_to_v2()
        if version < 3:
            logger.info("Migrating database %s to schema v3 (category rules)", self.path)
            self._conn.executescript(SCHEMA_V3)  # IF NOT EXISTS: safe to re-run
        # Keep the categories table in sync with the Category enum (new members get added).
        self._sync_categories()

    def _sync_categories(self) -> None:
        with self.atomic():
            self._conn.executemany(
                "INSERT INTO categories (name, applies_to) VALUES (?, ?)"
                " ON CONFLICT (name) DO UPDATE SET applies_to = excluded.applies_to",
                [(c.value, c.applies_to) for c in Category],
            )

    def _migrate_to_v2(self) -> None:
        """Schema v1 -> v2 in ONE transaction: all steps succeed, or none do.

        Old data that breaks the new rule is repaired instead of lost:
        e.g. an 'income' row with category 'food' becomes category 'other'.
        """
        conn = self._conn
        logger.info("Migrating database %s to schema v2", self.path)
        conn.execute("BEGIN")  # explicit: Python would not auto-begin before ALTER TABLE
        try:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(categories)")}
            if "applies_to" not in columns:
                conn.execute(V2_ADD_COLUMN)
            conn.executemany(
                "INSERT INTO categories (name, applies_to) VALUES (?, ?)"
                " ON CONFLICT (name) DO UPDATE SET applies_to = excluded.applies_to",
                [(c.value, c.applies_to) for c in Category],
            )
            fixed = conn.execute(V2_FIX_TRANSACTIONS).rowcount
            dropped = conn.execute(V2_FIX_BUDGETS).rowcount
            for trigger in V2_TRIGGERS:
                conn.execute(trigger)
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        if fixed or dropped:
            logger.warning(
                "Schema v2: moved %d transaction(s) to category 'other' and removed %d "
                "budget(s) on income categories",
                fixed,
                dropped,
            )

    # ---------- row <-> model conversion ----------

    @staticmethod
    def _row_to_transaction(row: sqlite3.Row) -> Transaction:
        return Transaction(
            id=row["id"],
            kind=Kind(row["kind"]),
            amount_paise=row["amount_paise"],
            category=Category(row["category"]),
            occurred_on=date.fromisoformat(row["occurred_on"]),
            note=row["note"],
        )

    # ---------- transactions CRUD ----------

    def add(self, tx: Transaction) -> Transaction:
        """Insert and return a copy that has the new id.

        If tx.id is None, SQLite picks the next id (INTEGER PRIMARY KEY).
        If tx.id is set (restore from backup), that id is kept.
        """
        with self.atomic():
            cursor = self._conn.execute(
                "INSERT INTO transactions (id, kind, amount_paise, category, occurred_on, note)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    tx.id,
                    tx.kind.value,
                    tx.amount_paise,
                    tx.category.value,
                    tx.occurred_on.isoformat(),
                    tx.note,
                ),
            )
        new_id = cursor.lastrowid
        assert new_id is not None  # an INSERT always sets lastrowid
        return replace(tx, id=new_id)

    def get(self, tx_id: int) -> Transaction:
        row = self._conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No transaction with id {tx_id}")
        return self._row_to_transaction(row)

    def find(self, filters: TransactionFilter | None = None) -> list[Transaction]:
        """Search. Only fixed SQL text is joined together; every value is a '?' parameter."""
        f = filters or TransactionFilter()
        clauses: list[str] = []
        params: list[str] = []
        if f.kind is not None:
            clauses.append("kind = ?")
            params.append(f.kind.value)
        if f.category is not None:
            clauses.append("category = ?")
            params.append(f.category.value)
        if f.start is not None:
            clauses.append("occurred_on >= ?")  # ISO dates sort correctly as text
            params.append(f.start.isoformat())
        if f.end is not None:
            clauses.append("occurred_on <= ?")
            params.append(f.end.isoformat())

        sql = "SELECT * FROM transactions"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY occurred_on, id"
        return [self._row_to_transaction(row) for row in self._conn.execute(sql, params)]

    def update(self, tx: Transaction) -> Transaction:
        if tx.id is None:
            raise ValueError("Cannot update a transaction that has no id")
        with self.atomic():
            cursor = self._conn.execute(
                "UPDATE transactions"
                " SET kind = ?, amount_paise = ?, category = ?, occurred_on = ?, note = ?"
                " WHERE id = ?",
                (
                    tx.kind.value,
                    tx.amount_paise,
                    tx.category.value,
                    tx.occurred_on.isoformat(),
                    tx.note,
                    tx.id,
                ),
            )
        if cursor.rowcount == 0:
            raise NotFoundError(f"No transaction with id {tx.id}")
        return tx

    def delete(self, tx_id: int) -> None:
        with self.atomic():
            cursor = self._conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        if cursor.rowcount == 0:
            raise NotFoundError(f"No transaction with id {tx_id}")

    def exists(self, tx: Transaction) -> bool:
        """True if a transaction with the same content (ignoring id) is already stored."""
        row = self._conn.execute(
            "SELECT 1 FROM transactions"
            " WHERE kind = ? AND amount_paise = ? AND category = ? AND occurred_on = ? AND note = ?"
            " LIMIT 1",
            (
                tx.kind.value,
                tx.amount_paise,
                tx.category.value,
                tx.occurred_on.isoformat(),
                tx.note,
            ),
        ).fetchone()
        return row is not None

    # ---------- budgets ----------

    def set_budget(self, budget: Budget) -> None:
        """Insert, or replace the limit if this category+month already has one (an "upsert")."""
        with self.atomic():
            self._conn.execute(
                "INSERT INTO budgets (category, month, limit_paise) VALUES (?, ?, ?)"
                " ON CONFLICT (category, month) DO UPDATE SET limit_paise = excluded.limit_paise",
                (budget.category.value, budget.month, budget.limit_paise),
            )

    def find_budgets(self, month: str | None = None) -> list[Budget]:
        if month is None:
            rows = self._conn.execute("SELECT * FROM budgets ORDER BY month, category")
        else:
            rows = self._conn.execute(
                "SELECT * FROM budgets WHERE month = ? ORDER BY category", (month,)
            )
        return [Budget(Category(r["category"]), r["month"], r["limit_paise"]) for r in rows]

    # ---------- category rules (GPay import) ----------

    def set_rule(self, rule: CategoryRule) -> None:
        with self.atomic():
            self._conn.execute(
                "INSERT INTO category_rules (keyword, category) VALUES (?, ?)"
                " ON CONFLICT (keyword) DO UPDATE SET category = excluded.category",
                (rule.keyword, rule.category.value),
            )

    def find_rules(self) -> list[CategoryRule]:
        rows = self._conn.execute("SELECT keyword, category FROM category_rules ORDER BY keyword")
        return [CategoryRule(r["keyword"], Category(r["category"])) for r in rows]

    def delete_rule(self, keyword: str) -> None:
        with self.atomic():
            cursor = self._conn.execute(
                "DELETE FROM category_rules WHERE keyword = ?", (" ".join(keyword.split()).lower(),)
            )
        if cursor.rowcount == 0:
            raise NotFoundError(f"No rule for '{keyword}'")

    def delete_all(self) -> None:
        """Remove every transaction and budget (used by restore, inside its atomic block)."""
        with self.atomic():
            self._conn.execute("DELETE FROM transactions")
            self._conn.execute("DELETE FROM budgets")
