"""Money conversion. Rule: never use float for money.

User text  --Decimal-->  exact decimal  --x100-->  int paise (stored in DB)
"125.50"               Decimal("125.50")         12550

Display goes the other way: 12550 -> "₹125.50".
"""

from decimal import Decimal, InvalidOperation

from expense_tracker.errors import ValidationError

PAISE_PER_RUPEE = 100
MAX_PAISE = 10**15  # ₹10 trillion: far above any real value, stops absurd input


def parse_amount(text: str) -> int:
    """Convert user text like '125.50' or '1,250' into integer paise.

    Must be a finite number, > 0, with at most 2 decimal places.
    """
    cleaned = text.strip().replace(",", "")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        raise ValidationError(f"'{text}' is not a valid amount") from None

    if not amount.is_finite():  # Decimal accepts 'NaN' and 'Infinity'; we do not
        raise ValidationError(f"'{text}' is not a valid amount")
    if amount <= 0:
        raise ValidationError("Amount must be greater than zero")
    exponent = amount.as_tuple().exponent  # Decimal("10.123") -> exponent -3
    if isinstance(exponent, int) and exponent < -2:
        raise ValidationError("Amount can have at most 2 decimal places")

    paise = int(amount * PAISE_PER_RUPEE)
    if paise > MAX_PAISE:
        raise ValidationError("Amount is too large")
    return paise


def format_paise(paise: int) -> str:
    """For display: 12550 -> '₹125.50', -150 -> '-₹1.50', 12345678 -> '₹123,456.78'."""
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), PAISE_PER_RUPEE)
    return f"{sign}₹{rupees:,}.{rest:02d}"


def paise_to_text(paise: int) -> str:
    """For files (CSV): 12550 -> '125.50'. No symbol, no commas, parse_amount reads it back."""
    rupees, rest = divmod(paise, PAISE_PER_RUPEE)
    return f"{rupees}.{rest:02d}"
