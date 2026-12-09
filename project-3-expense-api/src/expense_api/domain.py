"""The expense domain, the same rules as Project 1.

Kinds:       income | expense
Categories:  each belongs to income, to expense, or (only "other") to both
Money:       integer paise, never float.  "125.50" -> 12550

Why copy these rules instead of importing Project 1? Each project in the monorepo is an
independent app with its own dependencies. A shared package would couple them; for five
learning projects a small, clearly marked copy is simpler. (In a company the domain
would live in one shared library.)
"""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum

from expense_api.errors import DomainError

PAISE_PER_RUPEE = 100
MAX_PAISE = 10**15  # ₹10 trillion: stops absurd input
MAX_NOTE_LENGTH = 200


class Kind(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


class Category(StrEnum):
    # --- expense: where money GOES ---
    FOOD = "food"
    TRANSPORT = "transport"
    RENT = "rent"
    BILLS = "bills"
    SHOPPING = "shopping"
    HEALTH = "health"
    EDUCATION = "education"
    ENTERTAINMENT = "entertainment"
    # --- income: where money COMES FROM ---
    SALARY = "salary"
    FREELANCE = "freelance"
    EXPORT_BUSINESS = "export_business"
    SCRAP_BUSINESS = "scrap_business"
    RESEARCH_PAPER = "research_paper"
    INTEREST = "interest"
    GIFT = "gift"
    REFUND = "refund"
    # --- both ---
    OTHER = "other"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ")

    @property
    def applies_to(self) -> str:
        """'income', 'expense' or 'both'."""
        if self is Category.OTHER:
            return "both"
        return "income" if self in INCOME_ONLY else "expense"


INCOME_ONLY: frozenset[Category] = frozenset(
    {
        Category.SALARY,
        Category.FREELANCE,
        Category.EXPORT_BUSINESS,
        Category.SCRAP_BUSINESS,
        Category.RESEARCH_PAPER,
        Category.INTEREST,
        Category.GIFT,
        Category.REFUND,
    }
)


def categories_for(kind: Kind) -> list[Category]:
    return [c for c in Category if c.applies_to in ("both", kind.value)]


def check_category(kind: Kind, category: Category) -> None:
    """'salary' as an expense, or 'food' as income, is a DomainError."""
    if category.applies_to not in ("both", kind.value):
        allowed = ", ".join(c.value for c in categories_for(kind))
        raise DomainError(
            f"'{category.value}' is not an {kind.value} category. "
            f"{kind.value.capitalize()} categories: {allowed}"
        )


def to_paise(amount: Decimal) -> int:
    """Decimal('125.50') -> 12550. The schema already checked > 0 and 2 decimal places."""
    paise = int(amount * PAISE_PER_RUPEE)
    if paise > MAX_PAISE:
        raise DomainError("Amount is too large")
    return paise


def paise_to_text(paise: int) -> str:
    """12550 -> '125.50', -150 -> '-1.50' (a balance or budget can go negative).

    No currency symbol: clients format money for their own locale.
    """
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), PAISE_PER_RUPEE)
    return f"{sign}{rupees}.{rest:02d}"


# ---------------- months: "2026-12" in the API, the 1st of the month inside ----------------

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


def parse_month(text: str) -> date:
    """'2026-12' -> date(2026, 12, 1). The first day stands for the whole month."""
    if not re.fullmatch(MONTH_PATTERN, text):
        raise DomainError(f"'{text}' is not a month; use YYYY-MM, e.g. 2026-12")
    year, month = text.split("-")
    return date(int(year), int(month), 1)


def month_text(first_day: date) -> str:
    """date(2026, 12, 1) -> '2026-12'."""
    return f"{first_day.year:04d}-{first_day.month:02d}"


def month_of(day: date) -> date:
    """Any day -> the first day of its month."""
    return day.replace(day=1)


def month_bounds(first_day: date) -> tuple[date, date]:
    """(first day, first day of the NEXT month). Ranges are start <= day < end.

    Half-open ranges never need "how many days in February?": the end is simply
    the start of the next month.
    """
    if first_day.month == 12:
        return first_day, date(first_day.year + 1, 1, 1)
    return first_day, date(first_day.year, first_day.month + 1, 1)


def check_budget_category(category: Category) -> None:
    """Budgets limit SPENDING, so income categories (salary...) cannot have one."""
    if category.applies_to == "income":
        raise DomainError(
            f"'{category.value}' is an income category; budgets are spending limits "
            "for expense categories"
        )
