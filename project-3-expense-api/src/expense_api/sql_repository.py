"""PostgreSQL storage: the same 6 methods as InMemoryTransactionRepository.

Each method is ONE database transaction ("all or nothing"):

    with self._sessions.begin() as session:   # BEGIN
        session.add(row)                       # INSERT ...
                                               # COMMIT here, or ROLLBACK on an exception

A Session = one conversation with the database. sessionmaker = a factory that makes
sessions which borrow a connection from the Engine's pool and give it back after.
"""

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from expense_api.db import TransactionRow
from expense_api.domain import Category, Kind
from expense_api.repository import NewTransaction, TransactionRecord


def to_record(row: TransactionRow) -> TransactionRecord:
    return TransactionRecord(
        id=row.id,
        kind=Kind(row.kind),
        category=Category(row.category),
        amount_paise=row.amount_paise,
        occurred_on=row.occurred_on,
        note=row.note,
    )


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

    def list(self, *, limit: int, offset: int) -> tuple[list[TransactionRecord], int]:
        """Newest first. Two queries: one page of rows + the total count."""
        with self._sessions() as session:
            page = session.scalars(
                select(TransactionRow)
                .order_by(TransactionRow.occurred_on.desc(), TransactionRow.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            total = session.scalar(select(func.count()).select_from(TransactionRow)) or 0
            return [to_record(row) for row in page], total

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
