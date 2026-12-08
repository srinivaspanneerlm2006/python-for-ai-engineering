"""Read a Google Pay "transaction statement" PDF and turn it into transactions.

Two steps, kept separate on purpose:
  1. extract_text(pdf_bytes) -> str    : the only part that touches the PDF (uses pypdf)
  2. parse_statement(text)  -> entries : pure text parsing with regular expressions

Step 2 is pure, so tests can feed it plain text without building PDFs.

A GPay statement row looks roughly like this (pypdf may join or split the lines):

    01 Nov, 2026
    08:15 AM
    Paid to MURUGAN TEA STALL
    UPI Transaction ID: 430612345678
    Paid by State Bank of India 1234
    ₹25

"Paid to X"       -> expense (money went to X)
"Received from X" -> income  (money came from X)
"Self transfer"   -> skipped (moving money between your own accounts is neither)

GPay has no categories, so `suggest_category` guesses one from the payee name:
first the user's own remembered rules, then a small built-in keyword list.
"""

import io
import logging
import re
from dataclasses import dataclass
from datetime import date

from expense_tracker.errors import DataFileError, ValidationError
from expense_tracker.models import Category, CategoryRule, Kind
from expense_tracker.money import parse_amount

logger = logging.getLogger(__name__)

MAX_PDF_BYTES = 10 * 1024 * 1024  # a year of GPay history is far smaller than this
MAX_PAGES = 300

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
)}  # fmt: skip

# "01 Nov, 2026" / "1 November 2026" / "01 Nov 2026". (?i) = ignore case.
DATE_RE = re.compile(r"(?i)\b(\d{1,2})\s+([a-z]{3})[a-z]*,?\s+(\d{4})\b")
# Where a payee name stops: the next known label, an amount, a time, or the end.
_LABELS = r"UPI\s+Transaction\s+ID|Paid\s+by|Paid\s+to|Credited\s+to|Debited\s+from"
_STOP = rf"(?=\s+(?:{_LABELS}|₹|Rs\.?|INR|\d{{1,2}}:\d{{2}})|$)"
ACTION_RE = re.compile(
    rf"(?i)\b(Paid\s+to|Received\s+from|Self\s+transfer(?:\s+to)?)\s*(.*?){_STOP}"
)
AMOUNT_RE = re.compile(r"(?i)(?:₹|\bRs\.?|\bINR)\s*([\d,]+(?:\.\d{1,2})?)")
REFERENCE_RE = re.compile(r"(?i)UPI\s+Transaction\s+ID\s*:?\s*([A-Za-z0-9]{6,40})")


@dataclass(frozen=True, slots=True)
class StatementEntry:
    """One payment read from the statement, before a category is chosen."""

    occurred_on: date
    kind: Kind
    amount_paise: int
    payee: str
    reference: str = ""  # UPI transaction id: makes re-imports detectable

    @property
    def note(self) -> str:
        """What gets stored as the transaction note: payee + UPI id (max 200 chars)."""
        text = f"{self.payee} · UPI {self.reference}" if self.reference else self.payee
        return text[:200]


@dataclass(frozen=True, slots=True)
class ParsedStatement:
    entries: list[StatementEntry]
    self_transfers: int = 0  # skipped on purpose
    unreadable: int = 0  # a date + "Paid to/Received from" without a usable amount


# ---------------- step 1: PDF -> text ----------------


def extract_text(pdf_bytes: bytes) -> str:
    """All pages' text joined by newlines.

    Raises DataFileError for anything that is not a usable PDF.
    """
    # Imported here so the rest of the app (and its tests) work even without pypdf installed.
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise DataFileError("PDF is too large (max 10 MB)")
    if not pdf_bytes.startswith(b"%PDF-"):
        raise DataFileError("This file is not a PDF")
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DataFileError(
                "This PDF is password-protected. Save a copy without a password and try again"
            )
        if len(reader.pages) > MAX_PAGES:
            raise DataFileError(f"PDF has too many pages (max {MAX_PAGES})")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except DataFileError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, OSError) as error:
        # A broken or hostile file must become a clean error message, never a crash.
        logger.warning("Could not read PDF: %s", error)
        raise DataFileError("Could not read this PDF (it may be damaged)") from None


# ---------------- step 2: text -> entries ----------------


def _clean_payee(raw: str) -> str:
    name = " ".join(raw.split()).strip(" :-")
    if (
        name.isupper()
    ):  # GPay prints many names in CAPITALS: "MURUGAN TEA STALL" -> "Murugan Tea Stall"
        name = name.title()
    return name[:120] or "Unknown"


def _to_date(day: str, month: str, year: str) -> date | None:
    month_number = MONTHS.get(month.lower())
    if month_number is None:
        return None
    try:
        return date(int(year), month_number, int(day))
    except ValueError:  # 31 Feb etc.
        return None


def parse_statement(text: str) -> ParsedStatement:
    """Split the text at every date, then read one payment from each block.

    Blocks with no "Paid to / Received from" (headers, totals, page footers) are ignored.
    """
    dates: list[tuple[re.Match[str], date]] = []
    for m in DATE_RE.finditer(text):
        day = _to_date(*m.groups())
        if day is not None:
            dates.append((m, day))
    entries: list[StatementEntry] = []
    self_transfers = unreadable = 0
    for index, (match, day) in enumerate(dates):
        end = dates[index + 1][0].start() if index + 1 < len(dates) else len(text)
        block = " ".join(text[match.end() : end].split())  # one line, single spaces
        action = ACTION_RE.search(block)
        if action is None:
            continue
        verb = action.group(1).lower()
        if verb.startswith("self"):
            self_transfers += 1
            continue
        amount = AMOUNT_RE.search(block, action.end()) or AMOUNT_RE.search(block)
        try:
            if amount is None:
                raise ValidationError("no amount")
            paise = parse_amount(amount.group(1).replace(",", ""))
        except ValidationError:
            unreadable += 1
            continue
        reference = REFERENCE_RE.search(block)
        entries.append(
            StatementEntry(
                occurred_on=day,
                kind=Kind.EXPENSE if verb.startswith("paid") else Kind.INCOME,
                amount_paise=paise,
                payee=_clean_payee(action.group(2)),
                reference=reference.group(1) if reference else "",
            )
        )
    return ParsedStatement(entries, self_transfers, unreadable)


# ---------------- step 3: guess a category from the payee name ----------------

# Small starter list. The user's own remembered rules always win over these.
BUILTIN_RULES: dict[str, Category] = {
    **dict.fromkeys(
        ["swiggy", "zomato", "tea", "coffee", "cafe", "hotel", "restaurant", "bakery",
         "canteen", "mess", "juice", "biryani", "sweets", "tiffin"], Category.FOOD),
    **dict.fromkeys(
        ["uber", "ola", "rapido", "irctc", "redbus", "petrol", "fuel", "metro", "fastag",
         "parking"], Category.TRANSPORT),
    **dict.fromkeys(["rent"], Category.RENT),
    **dict.fromkeys(
        ["airtel", "jio", "bsnl", "electricity", "tneb", "tangedco", "recharge", "broadband",
         "indane"], Category.BILLS),
    **dict.fromkeys(
        ["amazon", "flipkart", "myntra", "meesho", "ajio", "dmart", "supermarket", "store",
         "mart"], Category.SHOPPING),
    **dict.fromkeys(
        ["pharmacy", "medical", "medicals", "apollo", "hospital", "clinic", "pharmeasy",
         "1mg", "lab"], Category.HEALTH),
    **dict.fromkeys(["udemy", "coursera", "school", "college", "tuition"], Category.EDUCATION),
    **dict.fromkeys(
        ["netflix", "spotify", "bookmyshow", "hotstar", "pvr", "inox"], Category.ENTERTAINMENT),
    **dict.fromkeys(["salary", "payroll"], Category.SALARY),
    **dict.fromkeys(["refund", "cashback"], Category.REFUND),
    **dict.fromkeys(["interest"], Category.INTEREST),
}  # fmt: skip


def _word_in(keyword: str, text: str) -> bool:
    """Whole-word match, so the rule 'tea' does not fire for 'Team Sports'."""
    return re.search(rf"(?i)(?<!\w){re.escape(keyword)}(?!\w)", text) is not None


def suggest_category(
    entry: StatementEntry, rules: list[CategoryRule]
) -> tuple[Category, str] | None:
    """(category, source) where source is 'rule' or 'builtin'; None when nothing matches.

    Longer keywords are tried first ('murugan tea' beats 'tea'), and a rule is only used
    when its category fits the kind (an income 'salary' rule never labels a payment).
    """
    allowed = ("both", entry.kind.value)
    for source, candidates in (
        ("rule", [(r.keyword, r.category) for r in rules]),
        ("builtin", list(BUILTIN_RULES.items())),
    ):
        for keyword, category in sorted(candidates, key=lambda kc: len(kc[0]), reverse=True):
            if category.applies_to in allowed and _word_in(keyword, entry.payee):
                return category, source
    return None
