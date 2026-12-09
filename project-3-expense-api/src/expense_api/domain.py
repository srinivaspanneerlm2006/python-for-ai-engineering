"""The expense domain, the same rules as Project 1.

Kinds:       income | expense
Categories:  each belongs to income, to expense, or (only "other") to both
Money:       integer paise, never float.  "125.50" -> 12550

Why copy these rules instead of importing Project 1? Each project in the monorepo is an
independent app with its own dependencies. A shared package would couple them; for five
learning projects a small, clearly marked copy is simpler. (In a company the domain
would live in one shared library.)
"""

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
    """12550 -> '125.50' (no symbol: clients format money for their own locale)."""
    rupees, rest = divmod(paise, PAISE_PER_RUPEE)
    return f"{rupees}.{rest:02d}"
