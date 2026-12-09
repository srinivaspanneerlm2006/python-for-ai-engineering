"""Business rules. No HTTP here: the same service could serve a CLI or a job queue.

router (HTTP: JSON, status codes) -> TransactionService (rules) -> repository (storage)
"""

from dataclasses import replace

from expense_api.domain import check_category, paise_to_text, to_paise
from expense_api.errors import NotFoundError
from expense_api.repository import NewTransaction, TransactionRecord, TransactionRepository
from expense_api.schemas import (
    TransactionCreate,
    TransactionOut,
    TransactionPage,
    TransactionUpdate,
)


def to_out(record: TransactionRecord) -> TransactionOut:
    return TransactionOut(
        id=record.id,
        kind=record.kind,
        category=record.category,
        amount=paise_to_text(record.amount_paise),
        amount_paise=record.amount_paise,
        occurred_on=record.occurred_on,
        note=record.note,
    )


class TransactionService:
    def __init__(self, repository: TransactionRepository) -> None:
        self.repository = repository

    def create(self, data: TransactionCreate) -> TransactionOut:
        check_category(data.kind, data.category)
        record = self.repository.add(
            NewTransaction(
                kind=data.kind,
                category=data.category,
                amount_paise=to_paise(data.amount),
                occurred_on=data.occurred_on,
                note=data.note,
            )
        )
        return to_out(record)

    def get(self, transaction_id: int) -> TransactionOut:
        return to_out(self._get_record(transaction_id))

    def list(self, *, limit: int, offset: int) -> TransactionPage:
        records, total = self.repository.list(limit=limit, offset=offset)
        return TransactionPage(
            items=[to_out(r) for r in records], total=total, limit=limit, offset=offset
        )

    def update(self, transaction_id: int, changes: TransactionUpdate) -> TransactionOut:
        """Merge only the fields the client sent, then check the rules on the RESULT.

        Example: the stored row is expense/food. PATCH {"kind": "income"} alone would give
        income/food, which is invalid, so it is refused even though "income" is a valid kind.
        """
        current = self._get_record(transaction_id)
        sent = changes.model_dump(exclude_unset=True)  # only fields present in the JSON
        if "amount" in sent:
            sent["amount_paise"] = to_paise(sent.pop("amount"))
        updated = replace(current, **sent)
        check_category(updated.kind, updated.category)
        saved = self.repository.save(updated)
        if saved is None:  # deleted by another request between our read and our write
            raise NotFoundError(f"Transaction {transaction_id} not found")
        return to_out(saved)

    def delete(self, transaction_id: int) -> None:
        if not self.repository.delete(transaction_id):
            raise NotFoundError(f"Transaction {transaction_id} not found")

    def _get_record(self, transaction_id: int) -> TransactionRecord:
        record = self.repository.get(transaction_id)
        if record is None:
            raise NotFoundError(f"Transaction {transaction_id} not found")
        return record
