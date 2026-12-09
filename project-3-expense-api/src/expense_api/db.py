"""Database tables as Python classes (SQLAlchemy 2.0 ORM).

    class TransactionRow(Base)          CREATE TABLE transactions (
        id: Mapped[int]          ->         id BIGINT GENERATED ... PRIMARY KEY,
        amount_paise: Mapped[int]->         amount_paise BIGINT NOT NULL,
        ...                                 ...)

Alembic reads these classes to write migrations; the repository uses them to read
and write rows. Python never builds SQL by pasting strings, so SQL injection is
impossible here.

The CHECK constraints repeat the domain rules INSIDE the database ("defense in
depth", like Project 1's triggers): even a bug in our code, or someone typing SQL by
hand, cannot store a negative amount or 'salary' as an expense.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    String,
    Text,
    create_engine,
    func,
)
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from expense_api.domain import INCOME_ONLY, MAX_NOTE_LENGTH, MAX_PAISE, Category, Kind

# Fixed names for constraints, so migrations can find them again later.
NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _sql_list(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)  # fixed enum values, never user input


KINDS = _sql_list([k.value for k in Kind])
INCOME = _sql_list(sorted(c.value for c in INCOME_ONLY))
EXPENSE = _sql_list([c.value for c in Category if c not in INCOME_ONLY and c is not Category.OTHER])


class UserRow(Base):
    """A person who can log in. We store a HASH of the password, never the password."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lower-case
    password_hash: Mapped[str] = mapped_column(Text)  # "$argon2id$v=19$m=65536,t=3,p=4$..."
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lower_case"),)


# ON DELETE CASCADE (below): deleting a user deletes their transactions and budgets too,
# so no row is ever left without an owner.


class TransactionRow(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # whose transaction this is
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(32))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    occurred_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(MAX_NOTE_LENGTH), server_default="")
    # timestamptz: stored in UTC, the database fills them in
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(f"amount_paise > 0 AND amount_paise <= {MAX_PAISE}", name="amount"),
        CheckConstraint(f"kind IN ({KINDS})", name="kind"),
        CheckConstraint(
            f"category = 'other'"
            f" OR (kind = 'income' AND category IN ({INCOME}))"
            f" OR (kind = 'expense' AND category IN ({EXPENSE}))",
            name="category_matches_kind",
        ),
        # Every query starts with WHERE user_id = ..., then sorts by date and id:
        # one index in exactly that order serves the list, the filters and the summary.
        Index("ix_transactions_user_id_occurred_on_id", "user_id", "occurred_on", "id"),
    )


class BudgetRow(Base):
    """One spending limit per (user, month, category). The trio IS the primary key:
    a second food budget for 2026-12 replaces the first instead of adding a row."""

    __tablename__ = "budgets"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    month: Mapped[date] = mapped_column(Date, primary_key=True)  # 1st of the month
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    limit_paise: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(f"limit_paise > 0 AND limit_paise <= {MAX_PAISE}", name="limit"),
        CheckConstraint("EXTRACT(DAY FROM month) = 1", name="month_is_first_day"),
        # budgets limit spending: expense categories and 'other', never income ones
        CheckConstraint(f"category = 'other' OR category IN ({EXPENSE})", name="expense_category"),
    )


def make_engine(url: URL | str) -> Engine:
    """One Engine per app: it keeps a POOL of open connections and reuses them.

    pool_pre_ping: test a pooled connection before use, so a restarted database
    gives a fresh connection instead of an error.
    """
    return create_engine(url, pool_pre_ping=True)
