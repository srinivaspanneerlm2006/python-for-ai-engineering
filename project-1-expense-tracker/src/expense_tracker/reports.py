"""Reports: pure functions. Input = transactions/budgets, output = numbers.

No database, no printing. That makes them trivial to test and reusable
later (Project 3 exposes these same reports through a REST API).
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from expense_tracker.errors import ValidationError
from expense_tracker.models import Budget, Category, Kind, Transaction, parse_month


@dataclass(frozen=True, slots=True)
class Summary:
    income_paise: int = 0
    expense_paise: int = 0

    @property
    def balance_paise(self) -> int:
        return self.income_paise - self.expense_paise


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    category: Category
    month: str
    limit_paise: int
    spent_paise: int

    @property
    def remaining_paise(self) -> int:
        return self.limit_paise - self.spent_paise  # negative when over budget

    @property
    def exceeded(self) -> bool:
        return self.spent_paise > self.limit_paise

    @property
    def percent_used(self) -> int:
        return self.spent_paise * 100 // self.limit_paise  # integer maths, no float


def month_bounds(month: str) -> tuple[date, date]:
    """'2028-02' -> (2028-02-01, 2028-02-29). calendar knows month lengths and leap years."""
    month = parse_month(month)
    year, month_number = (int(part) for part in month.split("-"))
    last_day = calendar.monthrange(year, month_number)[1]
    return date(year, month_number, 1), date(year, month_number, last_day)


def summarize(transactions: Iterable[Transaction]) -> Summary:
    income = expense = 0
    for tx in transactions:
        match tx.kind:
            case Kind.INCOME:
                income += tx.amount_paise
            case Kind.EXPENSE:
                expense += tx.amount_paise
    return Summary(income_paise=income, expense_paise=expense)


def by_category(
    transactions: Iterable[Transaction], kind: Kind = Kind.EXPENSE
) -> dict[Category, int]:
    """Total per category, biggest first. Categories with no entries are left out."""
    totals: defaultdict[Category, int] = defaultdict(int)  # missing key starts at 0
    for tx in transactions:
        if tx.kind is kind:
            totals[tx.category] += tx.amount_paise
    return dict(sorted(totals.items(), key=lambda item: item[1], reverse=True))


def by_month(transactions: Iterable[Transaction]) -> dict[str, Summary]:
    """{'2026-11': Summary(...), '2026-12': Summary(...)} in month order."""
    groups: defaultdict[str, list[Transaction]] = defaultdict(list)
    for tx in transactions:
        groups[tx.month].append(tx)
    return {month: summarize(groups[month]) for month in sorted(groups)}


def budget_status(
    budgets: Iterable[Budget], transactions: Iterable[Transaction]
) -> list[BudgetStatus]:
    """Compare each budget with what was spent in that category in that month."""
    spent: defaultdict[tuple[Category, str], int] = defaultdict(int)
    for tx in transactions:
        if tx.kind is Kind.EXPENSE:
            spent[(tx.category, tx.month)] += tx.amount_paise
    return [
        BudgetStatus(b.category, b.month, b.limit_paise, spent[(b.category, b.month)])
        for b in budgets
    ]


# ---------------- trends (monthly report over many months) ----------------


@dataclass(frozen=True, slots=True)
class MonthTrend:
    """Totals for one month: per category, plus transactions whose note matches a keyword."""

    month: str
    by_category: dict[Category, int]
    keyword_income_paise: int = 0
    keyword_expense_paise: int = 0
    keyword_count: int = 0


def month_sequence(end: str, count: int) -> list[str]:
    """The `count` months ending at `end`, oldest first.

    month_sequence("2026-02", 3) -> ["2025-12", "2026-01", "2026-02"]  (crosses the year)
    """
    year, month = (int(part) for part in parse_month(end).split("-"))
    index = year * 12 + (month - 1)  # months since year 0: easy to step backwards
    if index - count + 1 < 12:  # would go before year 1
        raise ValidationError("Month range starts before year 1")
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(index - count + 1, index + 1)]


def note_matches(tx: Transaction, keyword: str) -> bool:
    """Whole-word, case-insensitive match.

    'tea' matches 'Morning Tea' and 'tea + snacks' but NOT 'Team lunch'
    (a plain `in` check would wrongly count "team"). \\b = word boundary in a regex;
    re.escape() makes characters like '+' or '.' in the keyword literal.
    """
    pattern = rf"\b{re.escape(keyword)}\b"
    return re.search(pattern, tx.note, flags=re.IGNORECASE) is not None


def monthly_trends(
    transactions: Iterable[Transaction], months: list[str], keyword: str | None = None
) -> list[MonthTrend]:
    """One MonthTrend per month in `months` (months with no data get zeros)."""
    per_month: dict[str, defaultdict[Category, int]] = {m: defaultdict(int) for m in months}
    keyword_totals: dict[str, list[int]] = {m: [0, 0, 0] for m in months}  # income, expense, count
    for tx in transactions:
        if tx.month not in per_month:
            continue
        per_month[tx.month][tx.category] += tx.amount_paise
        if keyword and note_matches(tx, keyword):
            totals = keyword_totals[tx.month]
            totals[0 if tx.kind is Kind.INCOME else 1] += tx.amount_paise
            totals[2] += 1
    return [
        MonthTrend(m, dict(per_month[m]), *keyword_totals[m])  # * unpacks the 3 numbers
        for m in months
    ]
