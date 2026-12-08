"""Domain models: the "nouns" of the application.

Milestone 1 used dicts like {"kind": "expense", "amount": 100, ...}.
Problems with dicts: typo in a key is not caught, any value type is allowed,
nothing stops amount=-5. A dataclass fixes all three:
  - fields are fixed (typo -> AttributeError / TypeError)
  - fields have types (checked by mypy, and by __post_init__ at runtime)
  - __post_init__ validates, so an invalid Transaction can never exist.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Self

from expense_tracker.errors import ValidationError
from expense_tracker.money import parse_amount

MAX_NOTE_LENGTH = 200


class Kind(StrEnum):
    """A StrEnum member is also a real str: Kind.INCOME == "income" is True."""

    INCOME = "income"
    EXPENSE = "expense"


class Category(StrEnum):
    """Every category belongs to income, to expense, or (only OTHER) to both.

    Values use underscores ("export_business"); users may type spaces or hyphens.
    """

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
        """For display: Category.EXPORT_BUSINESS.label -> 'export business'."""
        return self.value.replace("_", " ")

    @property
    def applies_to(self) -> str:
        """'income', 'expense' or 'both'. Also stored in the database (categories table)."""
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
    """Categories allowed for a kind, in declaration order (OTHER last)."""
    return [c for c in Category if c.applies_to in ("both", kind.value)]


# ---------- small parsers: raw text -> typed value, or ValidationError ----------


def parse_choice[E: StrEnum](enum_cls: type[E], text: str, label: str) -> E:
    """Generic function (PEP 695 syntax): works for Kind, Category, any StrEnum.

    parse_choice(Kind, " Expense ", "kind") -> Kind.EXPENSE
    """
    normalised = text.strip().lower().replace(" ", "_").replace("-", "_")
    try:
        return enum_cls(normalised)
    except ValueError:
        allowed = ", ".join(member.value for member in enum_cls)
        raise ValidationError(f"Unknown {label} '{text}'. Allowed: {allowed}") from None


def parse_date(text: str, today: date | None = None) -> date:
    """'YYYY-MM-DD' -> date. Blank text means today (injectable for tests)."""
    text = text.strip()
    if not text:
        return today or date.today()
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"'{text}' is not a valid date (use YYYY-MM-DD)") from None


def parse_month(text: str) -> str:
    """Validate and normalise a month: '2026-1' or '2026-01' -> '2026-01'."""
    try:
        parsed = datetime.strptime(text.strip(), "%Y-%m")
    except ValueError:
        raise ValidationError(f"'{text}' is not a valid month (use YYYY-MM)") from None
    return month_key(parsed.date())


def month_key(day: date) -> str:
    """date(2026, 3, 9) -> '2026-03'. Used to group by month."""
    return f"{day.year:04d}-{day.month:02d}"


def _check_positive_int(value: object, label: str) -> None:
    # bool is a subclass of int (True == 1), so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError(f"{label} must be a positive whole number of paise")


# ---------- models ----------


@dataclass(frozen=True, slots=True)
class Transaction:
    """One income or expense entry.

    frozen=True -> immutable: change it with dataclasses.replace(), which
                   creates a new object (and runs __post_init__ again).
    slots=True  -> fixed attributes, less memory, typo assignments fail.
    """

    kind: Kind
    amount_paise: int
    category: Category
    occurred_on: date
    note: str = ""
    id: int | None = None  # None until the database assigns one

    def __post_init__(self) -> None:
        if not isinstance(self.kind, Kind):
            raise ValidationError(f"kind must be a Kind, got {self.kind!r}")
        if not isinstance(self.category, Category):
            raise ValidationError(f"category must be a Category, got {self.category!r}")
        if self.category.applies_to not in ("both", self.kind.value):
            allowed = ", ".join(c.value for c in categories_for(self.kind))
            raise ValidationError(
                f"'{self.category.label}' is not an {self.kind} category. "
                f"{self.kind.capitalize()} categories: {allowed}"
            )
        _check_positive_int(self.amount_paise, "amount")
        if not isinstance(self.occurred_on, date):
            raise ValidationError("occurred_on must be a date")
        if not isinstance(self.note, str) or len(self.note) > MAX_NOTE_LENGTH:
            raise ValidationError(f"note must be text of at most {MAX_NOTE_LENGTH} characters")
        if self.id is not None:
            _check_positive_int(self.id, "id")

    @classmethod
    def from_input(
        cls,
        kind: str,
        amount: str,
        category: str,
        date_text: str = "",
        note: str = "",
        *,
        today: date | None = None,
    ) -> Self:
        """Alternative constructor: build from raw text typed by a user or read from CSV."""
        return cls(
            kind=parse_choice(Kind, kind, "kind"),
            amount_paise=parse_amount(amount),
            category=parse_choice(Category, category, "category"),
            occurred_on=parse_date(date_text, today),
            note=note.strip(),
        )

    @property
    def signed_paise(self) -> int:
        """+amount for income, -amount for expense. A property is read like an attribute."""
        return self.amount_paise if self.kind is Kind.INCOME else -self.amount_paise

    @property
    def month(self) -> str:
        return month_key(self.occurred_on)

    def content_key(self) -> tuple[Kind, int, Category, date, str]:
        """Everything except id. Two transactions with equal keys are duplicates."""
        return (self.kind, self.amount_paise, self.category, self.occurred_on, self.note)


@dataclass(frozen=True, slots=True)
class Budget:
    """Spending limit for one category in one month."""

    category: Category
    month: str  # 'YYYY-MM'
    limit_paise: int

    def __post_init__(self) -> None:
        if not isinstance(self.category, Category):
            raise ValidationError(f"category must be a Category, got {self.category!r}")
        if self.category.applies_to == "income":
            raise ValidationError(
                f"Budgets are spending limits, so '{self.category.label}' (an income category) "
                "cannot have one"
            )
        if not isinstance(self.month, str) or parse_month(self.month) != self.month:
            raise ValidationError(f"month must look like 2026-12, got {self.month!r}")
        _check_positive_int(self.limit_paise, "budget limit")


MAX_RULE_KEYWORD_LENGTH = 50


@dataclass(frozen=True, slots=True)
class CategoryRule:
    """'If a payee name contains this word, use this category.'

    e.g. CategoryRule("murugan tea", Category.FOOD). Used when importing GPay statements.
    The keyword is stored lower-case, so matching ignores case.
    """

    keyword: str
    category: Category

    def __post_init__(self) -> None:
        if not isinstance(self.category, Category):
            raise ValidationError(f"category must be a Category, got {self.category!r}")
        if not isinstance(self.keyword, str):
            raise ValidationError("rule keyword must be text")
        cleaned = " ".join(self.keyword.split()).lower()  # trim + collapse inner spaces
        if not cleaned or len(cleaned) > MAX_RULE_KEYWORD_LENGTH:
            raise ValidationError(f"rule keyword must be 1-{MAX_RULE_KEYWORD_LENGTH} characters")
        # frozen dataclass: normal assignment is blocked, object.__setattr__ is the escape hatch
        object.__setattr__(self, "keyword", cleaned)
