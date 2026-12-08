"""Service layer: application use cases ("add a transaction", "monthly report").

It turns raw text from the CLI into models, applies business rules, calls the
repository, and logs what happened. It knows nothing about argparse or print(),
so a REST API (Project 3) can reuse it unchanged.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date

from expense_tracker import gpay, reports
from expense_tracker.errors import ValidationError
from expense_tracker.models import (
    Budget,
    Category,
    CategoryRule,
    Kind,
    Transaction,
    month_key,
    parse_choice,
    parse_date,
    parse_month,
)
from expense_tracker.money import parse_amount
from expense_tracker.repository import TransactionFilter, TransactionRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MonthReport:
    month: str
    summary: reports.Summary
    spending_by_category: dict[Category, int]
    income_by_category: dict[Category, int]
    budgets: list[reports.BudgetStatus]


@dataclass(frozen=True, slots=True)
class ImportCandidate:
    """One statement row as shown in the review screen."""

    entry: gpay.StatementEntry
    category: Category  # suggested (OTHER when nothing matched)
    source: str  # 'rule', 'builtin' or 'none' (= needs your review)
    duplicate: bool  # already in the database (same date, amount, payee, UPI id)


@dataclass(frozen=True, slots=True)
class ImportPreview:
    candidates: list[ImportCandidate]
    self_transfers: int
    unreadable: int


@dataclass(frozen=True, slots=True)
class ImportChoice:
    """What the user confirmed for one row: the entry plus the category they picked."""

    entry: gpay.StatementEntry
    category: Category


@dataclass(frozen=True, slots=True)
class ImportResult:
    imported: int
    duplicates: int
    rules_saved: int


class ExpenseService:
    def __init__(
        self, repository: TransactionRepository, today: Callable[[], date] = date.today
    ) -> None:
        # Dependency injection: the repository and the clock come from outside.
        # Tests pass a temporary DB and a fixed date.
        self.repository = repository
        self._today = today

    def current_month(self) -> str:
        return month_key(self._today())

    # ---------- transactions ----------

    def add(
        self, kind: str, amount: str, category: str, date_text: str = "", note: str = ""
    ) -> Transaction:
        tx = Transaction.from_input(kind, amount, category, date_text, note, today=self._today())
        saved = self.repository.add(tx)
        logger.info("Added transaction id=%s kind=%s", saved.id, saved.kind)
        return saved

    def edit(
        self,
        tx_id: int,
        *,
        kind: str | None = None,
        amount: str | None = None,
        category: str | None = None,
        date_text: str | None = None,
        note: str | None = None,
    ) -> Transaction:
        """Change only the fields that were given (None = keep the old value)."""
        given = {
            "kind": kind,
            "amount": amount,
            "category": category,
            "date": date_text,
            "note": note,
        }
        changed_fields = sorted(name for name, value in given.items() if value is not None)
        if not changed_fields:
            raise ValidationError("Nothing to change: give at least one field to edit")

        current = self.repository.get(tx_id)
        # replace() builds a NEW frozen object; __post_init__ validates it again.
        updated = replace(
            current,
            kind=parse_choice(Kind, kind, "kind") if kind is not None else current.kind,
            amount_paise=parse_amount(amount) if amount is not None else current.amount_paise,
            category=(
                parse_choice(Category, category, "category")
                if category is not None
                else current.category
            ),
            occurred_on=(
                parse_date(date_text, self._today())
                if date_text is not None
                else current.occurred_on
            ),
            note=note.strip() if note is not None else current.note,
        )
        self.repository.update(updated)
        logger.info("Edited transaction id=%s fields=%s", tx_id, changed_fields)
        return updated

    def delete(self, tx_id: int) -> None:
        self.repository.delete(tx_id)
        logger.info("Deleted transaction id=%s", tx_id)

    def transactions(
        self,
        *,
        kind: str | None = None,
        category: str | None = None,
        start: str | None = None,
        end: str | None = None,
        month: str | None = None,
    ) -> list[Transaction]:
        """List with optional filters. `month` is a shortcut for start..end of that month."""
        start_date: date | None
        end_date: date | None
        if month is not None:
            if start is not None or end is not None:
                raise ValidationError("Use either month or start/end, not both")
            start_date, end_date = reports.month_bounds(month)
        else:
            start_date = parse_date(start) if start else None
            end_date = parse_date(end) if end else None
        if start_date and end_date and start_date > end_date:
            raise ValidationError("Start date is after end date")

        filters = TransactionFilter(
            kind=parse_choice(Kind, kind, "kind") if kind else None,
            category=parse_choice(Category, category, "category") if category else None,
            start=start_date,
            end=end_date,
        )
        return self.repository.find(filters)

    # ---------- budgets & reports ----------

    def set_budget(self, category: str, amount: str, month: str | None = None) -> Budget:
        budget = Budget(
            category=parse_choice(Category, category, "category"),
            month=parse_month(month) if month else self.current_month(),
            limit_paise=parse_amount(amount),
        )
        self.repository.set_budget(budget)
        logger.info("Budget set category=%s month=%s", budget.category, budget.month)
        return budget

    def month_report(self, month: str | None = None) -> MonthReport:
        month = parse_month(month) if month else self.current_month()
        txs = self.transactions(month=month)
        return MonthReport(
            month=month,
            summary=reports.summarize(txs),
            spending_by_category=reports.by_category(txs, Kind.EXPENSE),
            income_by_category=reports.by_category(txs, Kind.INCOME),
            budgets=reports.budget_status(self.repository.find_budgets(month), txs),
        )

    def trends(
        self, end_month: str | None = None, months: int = 12, keyword: str | None = None
    ) -> list[reports.MonthTrend]:
        """Per-category totals for `months` months ending at `end_month` (default: this month).

        `keyword` also totals transactions whose note contains it, e.g. 'tea'.
        """
        if not 1 <= months <= 36:
            raise ValidationError("months must be between 1 and 36")
        keyword = (keyword or "").strip() or None
        if keyword is not None and len(keyword) > 50:
            raise ValidationError("keyword is too long (max 50 characters)")
        sequence = reports.month_sequence(end_month or self.current_month(), months)
        start, _ = reports.month_bounds(sequence[0])
        _, end = reports.month_bounds(sequence[-1])
        txs = self.repository.find(TransactionFilter(start=start, end=end))
        return reports.monthly_trends(txs, sequence, keyword)

    # ---------- GPay statement import ----------

    def preview_gpay(self, pdf_bytes: bytes) -> ImportPreview:
        """Read the PDF and suggest a category for every row. Saves nothing."""
        parsed = gpay.parse_statement(gpay.extract_text(pdf_bytes))
        if not parsed.entries:
            raise ValidationError(
                "No GPay payments found in this PDF. Is it a Google Pay transaction statement?"
            )
        rules = self.repository.find_rules()
        candidates = []
        for entry in parsed.entries:
            suggestion = gpay.suggest_category(entry, rules)
            category, source = suggestion if suggestion else (Category.OTHER, "none")
            tx = self._statement_tx(entry, category)
            candidates.append(ImportCandidate(entry, category, source, self.repository.exists(tx)))
        logger.info("GPay preview: %d rows", len(candidates))
        return ImportPreview(candidates, parsed.self_transfers, parsed.unreadable)

    @staticmethod
    def _statement_tx(entry: gpay.StatementEntry, category: Category) -> Transaction:
        return Transaction(entry.kind, entry.amount_paise, category, entry.occurred_on, entry.note)

    def import_gpay(self, choices: list[ImportChoice], *, remember: bool = True) -> ImportResult:
        """Save the confirmed rows in ONE transaction; skip rows already in the database.

        remember=True stores "payee -> category" so the next statement is categorised for you.
        """
        txs = [
            self._statement_tx(c.entry, c.category) for c in choices
        ]  # validates every row first
        imported = duplicates = 0
        rules: dict[str, CategoryRule] = {}
        with self.repository.atomic():
            for choice, tx in zip(choices, txs, strict=True):
                if self.repository.exists(tx):
                    duplicates += 1
                    continue
                self.repository.add(tx)
                imported += 1
                if remember and choice.category is not Category.OTHER:
                    rule = CategoryRule(choice.entry.payee[:50], choice.category)
                    rules[rule.keyword] = rule  # last choice for a payee wins
            for rule in rules.values():
                self.repository.set_rule(rule)
        logger.info(
            "GPay import: %d imported, %d duplicates, %d rules", imported, duplicates, len(rules)
        )
        return ImportResult(imported, duplicates, len(rules))

    def rules(self) -> list[CategoryRule]:
        return self.repository.find_rules()

    def set_rule(self, keyword: str, category: str) -> CategoryRule:
        rule = CategoryRule(keyword, parse_choice(Category, category, "category"))
        self.repository.set_rule(rule)
        return rule

    def delete_rule(self, keyword: str) -> None:
        self.repository.delete_rule(keyword)

    def monthly_overview(self, year: int | None = None) -> dict[str, reports.Summary]:
        if year is None:
            return reports.by_month(self.repository.find())
        if not 1 <= year <= 9999:
            raise ValidationError(f"Invalid year {year}")
        filters = TransactionFilter(start=date(year, 1, 1), end=date(year, 12, 31))
        return reports.by_month(self.repository.find(filters))
