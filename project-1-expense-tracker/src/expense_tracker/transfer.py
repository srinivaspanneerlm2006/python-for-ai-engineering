"""File import/export: CSV for spreadsheets, JSON for full backups.

CSV format (one transaction per row, header required):
    date,kind,category,amount,note
    2026-12-02,expense,food,120.50,lunch

Duplicate policy for import: a row whose date, kind, category, amount and note
are all identical to an existing transaction (or an earlier row in the same
file) is skipped and counted as a duplicate. Importing the same file twice is
therefore safe.

Import is all-or-nothing at the database level: valid rows are written in one
transaction, so a crash half-way leaves the database unchanged.
"""

import csv
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, TextIO

from expense_tracker.errors import DataFileError, ValidationError
from expense_tracker.models import Budget, Category, Kind, Transaction
from expense_tracker.money import paise_to_text
from expense_tracker.repository import TransactionRepository

logger = logging.getLogger(__name__)

CSV_FIELDS = ("date", "kind", "category", "amount", "note")
REQUIRED_CSV_FIELDS = frozenset({"date", "kind", "category", "amount"})
BACKUP_FORMAT = "expense-tracker-backup"
BACKUP_VERSION = 1


@dataclass(slots=True)
class ImportResult:
    imported: int = 0
    duplicates: int = 0
    # field(default_factory=list): every result gets its OWN new list.
    # A plain `= []` default would be shared by all instances (classic bug).
    errors: list[tuple[int, str]] = field(default_factory=list)


# ---------------- CSV ----------------


def write_csv(transactions: Iterable[Transaction], file: TextIO) -> int:
    """Write CSV rows to any open text stream (a file, or io.StringIO for the web UI)."""
    writer = csv.DictWriter(file, fieldnames=CSV_FIELDS)
    writer.writeheader()
    count = 0
    for tx in transactions:
        writer.writerow(
            {
                "date": tx.occurred_on.isoformat(),
                "kind": tx.kind.value,
                "category": tx.category.value,
                "amount": paise_to_text(tx.amount_paise),
                "note": tx.note,
            }
        )
        count += 1
    return count


def export_csv(transactions: Iterable[Transaction], path: Path) -> int:
    """Write transactions to a CSV file. Returns how many rows were written."""
    # newline="" is required by the csv module, otherwise Windows gets blank lines.
    with path.open("w", encoding="utf-8", newline="") as file:
        count = write_csv(transactions, file)
    logger.info("Exported %d transactions to %s", count, path)
    return count


def _read_csv_rows(path: Path) -> tuple[list[Transaction], list[tuple[int, str]]]:
    """Parse and validate every row. Returns (valid transactions, [(line, error)])."""
    valid: list[Transaction] = []
    errors: list[tuple[int, str]] = []
    try:
        # utf-8-sig also accepts files saved by Excel, which start with a BOM marker.
        with path.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            columns = set(reader.fieldnames or [])
            if missing := REQUIRED_CSV_FIELDS - columns:
                raise DataFileError(
                    f"CSV is missing column(s): {', '.join(sorted(missing))}. "
                    f"Expected header: {','.join(CSV_FIELDS)}"
                )
            for row in reader:
                line = reader.line_num
                # A short row gives None for missing values: `or ""` turns that into "".
                values = {name: (row.get(name) or "").strip() for name in CSV_FIELDS}
                if not any(values.values()):
                    continue  # skip completely empty lines
                if not values["date"]:
                    errors.append((line, "date is required"))
                    continue
                try:
                    tx = Transaction.from_input(
                        values["kind"],
                        values["amount"],
                        values["category"],
                        values["date"],
                        values["note"],
                    )
                except ValidationError as error:
                    errors.append((line, str(error)))
                else:  # runs only when no exception happened
                    valid.append(tx)
    except FileNotFoundError:
        raise DataFileError(f"File not found: {path}") from None
    except UnicodeDecodeError:
        raise DataFileError(f"{path} is not a UTF-8 text file") from None
    except csv.Error as error:
        raise DataFileError(f"{path} is not valid CSV: {error}") from None
    return valid, errors


def import_csv(repository: TransactionRepository, path: Path) -> ImportResult:
    transactions, errors = _read_csv_rows(path)
    result = ImportResult(errors=errors)
    with repository.atomic():
        for tx in transactions:
            # exists() also sees rows added earlier in this same (uncommitted) transaction.
            if repository.exists(tx):
                result.duplicates += 1
            else:
                repository.add(tx)
                result.imported += 1
    logger.info(
        "Imported %s: %d added, %d duplicates, %d errors",
        path,
        result.imported,
        result.duplicates,
        len(result.errors),
    )
    return result


# ---------------- JSON backup / restore ----------------


def _transaction_to_dict(tx: Transaction) -> dict[str, Any]:
    return {
        "id": tx.id,
        "date": tx.occurred_on.isoformat(),
        "kind": tx.kind.value,
        "category": tx.category.value,
        "amount_paise": tx.amount_paise,
        "note": tx.note,
    }


def _transaction_from_dict(data: dict[str, Any]) -> Transaction:
    return Transaction(
        id=data["id"],
        occurred_on=date.fromisoformat(data["date"]),
        kind=Kind(data["kind"]),
        category=Category(data["category"]),
        amount_paise=data["amount_paise"],
        note=data.get("note", ""),
    )


def _budget_to_dict(budget: Budget) -> dict[str, Any]:
    return {
        "category": budget.category.value,
        "month": budget.month,
        "limit_paise": budget.limit_paise,
    }


def _budget_from_dict(data: dict[str, Any]) -> Budget:
    return Budget(Category(data["category"]), data["month"], data["limit_paise"])


def _write_text_atomically(path: Path, text: str) -> None:
    """Write to a temp file, then rename over the target.

    A rename is atomic on the same filesystem: if the program dies half-way,
    the old backup is still intact instead of a half-written file.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def backup_json(repository: TransactionRepository, path: Path) -> tuple[int, int]:
    """Save everything to a JSON file. Returns (transactions, budgets) counts."""
    transactions = repository.find()
    budgets = repository.find_budgets()
    document = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "transactions": [_transaction_to_dict(tx) for tx in transactions],
        "budgets": [_budget_to_dict(b) for b in budgets],
    }
    # ensure_ascii=False keeps ₹ and Tamil text readable instead of \u escapes.
    _write_text_atomically(path, json.dumps(document, ensure_ascii=False, indent=2))
    logger.info("Backup written to %s", path)
    return len(transactions), len(budgets)


def restore_json(repository: TransactionRepository, path: Path) -> tuple[int, int]:
    """Replace ALL data with the backup's content. Validates everything before deleting."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DataFileError(f"File not found: {path}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DataFileError(f"{path} is not a valid JSON file: {error}") from None

    if not isinstance(document, dict) or document.get("format") != BACKUP_FORMAT:
        raise DataFileError(f"{path} is not an expense-tracker backup")
    if document.get("version") != BACKUP_VERSION:
        raise DataFileError(f"Unsupported backup version: {document.get('version')!r}")

    # Step 1: parse everything. If any record is bad, stop before touching the DB.
    try:
        transactions = [_transaction_from_dict(d) for d in document["transactions"]]
        budgets = [_budget_from_dict(d) for d in document["budgets"]]
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise DataFileError(f"Backup contains an invalid record: {error!r}") from None

    # Step 2: replace in one transaction. Any failure -> rollback -> old data kept.
    with repository.atomic():
        repository.delete_all()
        for tx in transactions:
            repository.add(tx)
        for budget in budgets:
            repository.set_budget(budget)
    logger.warning("Restored %s: all previous data was replaced", path)
    return len(transactions), len(budgets)
