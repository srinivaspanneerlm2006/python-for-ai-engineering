"""PostgreSQL storage: the same methods as the in-memory versions.

Each method is ONE database transaction ("all or nothing"):

    with self._sessions.begin() as session:   # BEGIN
        session.add(row)                       # INSERT ...
                                               # COMMIT here, or ROLLBACK on an exception

A Session = one conversation with the database. sessionmaker = a factory that makes
sessions which borrow a connection from the Engine's pool and give it back after.

Filters, sorting, paging and sums all run INSIDE PostgreSQL (WHERE, ORDER BY,
LIMIT/OFFSET, GROUP BY): only the rows we need travel to Python.
"""

from datetime import date
from typing import Any

from sqlalchemy import Select, UnaryExpression, delete, func, literal_column, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.db import BudgetRow, TransactionRow
from expense_api.domain import Category, Kind
from expense_api.repository import (
    BudgetRecord,
    CategoryTotal,
    NewTransaction,
    Storage,
    TransactionFilter,
    TransactionRecord,
    TransactionSort,
)

T = TransactionRow
ORDER_BY: dict[TransactionSort, tuple[UnaryExpression[Any], UnaryExpression[Any]]] = {
    TransactionSort.NEWEST: (T.occurred_on.desc(), T.id.desc()),
    TransactionSort.OLDEST: (T.occurred_on.asc(), T.id.asc()),
    TransactionSort.LARGEST: (T.amount_paise.desc(), T.id.desc()),
    TransactionSort.SMALLEST: (T.amount_paise.asc(), T.id.asc()),
}


def to_record(row: TransactionRow) -> TransactionRecord:
    return TransactionRecord(
        id=row.id,
        kind=Kind(row.kind),
        category=Category(row.category),
        amount_paise=row.amount_paise,
        occurred_on=row.occurred_on,
        note=row.note,
    )


def apply_filter[Q: Select[Any]](query: Q, where: TransactionFilter) -> Q:
    """Add one WHERE condition per filter that is set. Values are sent as parameters,
    never pasted into the SQL text: no SQL injection."""
    if where.kind is not None:
        query = query.where(T.kind == where.kind.value)
    if where.category is not None:
        query = query.where(T.category == where.category.value)
    if where.start is not None:
        query = query.where(T.occurred_on >= where.start)
    if where.end is not None:
        query = query.where(T.occurred_on < where.end)
    if where.text is not None:
        # ILIKE '%tea%', with % and _ in the user's text escaped so they match literally
        query = query.where(T.note.icontains(where.text, autoescape=True))
    return query


class SqlTransactionRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def add(self, new: NewTransaction) -> TransactionRecord:
        with self._sessions.begin() as session:
            row = TransactionRow(
                kind=new.kind.value,
                category=new.category.value,
                amount_paise=new.amount_paise,
                occurred_on=new.occurred_on,
                note=new.note,
            )
            session.add(row)
            session.flush()  # sends the INSERT now, so PostgreSQL fills in row.id
            return to_record(row)

    def get(self, transaction_id: int) -> TransactionRecord | None:
        with self._sessions() as session:
            row = session.get(TransactionRow, transaction_id)  # SELECT ... WHERE id = %s
            return to_record(row) if row is not None else None

    def search(
        self, where: TransactionFilter, *, sort: TransactionSort, limit: int, offset: int
    ) -> tuple[list[TransactionRecord], int]:
        """Two queries with the SAME filter: one page of rows + how many match in total."""
        rows_query = apply_filter(select(T), where).order_by(*ORDER_BY[sort])
        count_query = apply_filter(select(func.count()).select_from(T), where)
        with self._sessions() as session:
            page = session.scalars(rows_query.limit(limit).offset(offset)).all()
            total = session.scalar(count_query) or 0
            return [to_record(row) for row in page], total

    def totals(self, start: date, end: date) -> list[CategoryTotal]:
        """SELECT kind, category, SUM(amount_paise), COUNT(*) ... GROUP BY kind, category"""
        query = (
            select(T.kind, T.category, func.sum(T.amount_paise), func.count())
            .where(T.occurred_on >= start, T.occurred_on < end)
            .group_by(T.kind, T.category)
        )
        with self._sessions() as session:
            return [
                CategoryTotal(Kind(kind), Category(category), int(total), count)
                for kind, category, total, count in session.execute(query).all()
            ]

    def save(self, record: TransactionRecord) -> TransactionRecord | None:
        with self._sessions.begin() as session:
            row = session.scalar(
                update(TransactionRow)
                .where(TransactionRow.id == record.id)
                .values(
                    kind=record.kind.value,
                    category=record.category.value,
                    amount_paise=record.amount_paise,
                    occurred_on=record.occurred_on,
                    note=record.note,
                    updated_at=func.now(),
                )
                .returning(TransactionRow)  # UPDATE ... RETURNING *: the row as saved
            )
            return to_record(row) if row is not None else None

    def delete(self, transaction_id: int) -> bool:
        with self._sessions.begin() as session:
            deleted = session.scalar(
                delete(TransactionRow)
                .where(TransactionRow.id == transaction_id)
                .returning(TransactionRow.id)
            )
            return deleted is not None

    def ping(self) -> bool:
        try:
            with self._sessions() as session:
                session.execute(text("SELECT 1"))
            return True
        except OperationalError:
            return False


class SqlBudgetRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def put(self, budget: BudgetRecord) -> bool:
        """'Upsert' in ONE statement, safe even when two requests race:

            INSERT INTO budgets ... VALUES (...)
            ON CONFLICT (month, category) DO UPDATE SET limit_paise = EXCLUDED.limit_paise
            RETURNING (xmax = 0)

        xmax is a PostgreSQL system column: 0 for a freshly inserted row, non-zero when
        the row was updated. That is how we know to answer 201 Created or 200 OK.
        """
        statement = insert(BudgetRow).values(
            month=budget.month, category=budget.category.value, limit_paise=budget.limit_paise
        )
        statement = statement.on_conflict_do_update(
            index_elements=[BudgetRow.month, BudgetRow.category],
            set_={"limit_paise": statement.excluded.limit_paise, "updated_at": func.now()},
        )
        with self._sessions.begin() as session:
            return bool(session.scalar(statement.returning(literal_column("xmax = 0"))))

    def for_month(self, month: date) -> list[BudgetRecord]:
        query = select(BudgetRow).where(BudgetRow.month == month).order_by(BudgetRow.category)
        with self._sessions() as session:
            return [
                BudgetRecord(row.month, Category(row.category), row.limit_paise)
                for row in session.scalars(query).all()
            ]

    def delete(self, month: date, category: Category) -> bool:
        with self._sessions.begin() as session:
            deleted = session.scalar(
                delete(BudgetRow)
                .where(BudgetRow.month == month, BudgetRow.category == category.value)
                .returning(BudgetRow.month)
            )
            return deleted is not None


def postgres_storage(sessions: sessionmaker[Session]) -> Storage:
    return Storage("postgres", SqlTransactionRepository(sessions), SqlBudgetRepository(sessions))
