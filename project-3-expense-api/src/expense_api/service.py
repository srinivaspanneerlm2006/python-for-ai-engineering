"""Business rules. No HTTP here: the same services could serve a CLI or a job queue.

router (HTTP: JSON, status codes) -> services (rules) -> repositories (storage)

    TransactionService  create / read / filter / update / delete transactions
    BudgetService       spending limits per expense category per month, and how much is used
    ReportService       the monthly summary: totals, per category, budgets
    AuthService         sign up, log in, "who is this token?"   (M4)

M4: every method takes the logged-in user's id and passes it to storage.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

from pwdlib import PasswordHash

from expense_api.domain import (
    Category,
    Kind,
    check_budget_category,
    check_category,
    month_bounds,
    month_of,
    month_text,
    parse_month,
    to_paise,
)
from expense_api.errors import AuthError, ConflictError, NotFoundError
from expense_api.repository import (
    BudgetRecord,
    CategoryTotal,
    NewTransaction,
    Storage,
    TransactionFilter,
    TransactionRecord,
    TransactionRepository,
    UserRecord,
)
from expense_api.schemas import (
    BudgetIn,
    BudgetOut,
    CategoryTotalOut,
    Money,
    MonthSummary,
    TransactionCreate,
    TransactionOut,
    TransactionPage,
    TransactionQuery,
    TransactionUpdate,
    UserCreate,
    UserOut,
)
from expense_api.security import TokenService

Today = Callable[[], date]


def to_out(record: TransactionRecord) -> TransactionOut:
    money = Money.of(record.amount_paise)
    return TransactionOut(
        id=record.id,
        kind=record.kind,
        category=record.category,
        amount=money.amount,
        amount_paise=money.amount_paise,
        occurred_on=record.occurred_on,
        note=record.note,
    )


def to_filter(query: TransactionQuery) -> TransactionFilter:
    """API words -> storage words. The API's `end` is inclusive (people say "1st to 31st");
    storage ranges are half-open, so the end moves one day later."""
    if query.kind is not None and query.category is not None:
        check_category(query.kind, query.category)  # ?kind=income&category=food: never matches
    start, end = query.start, query.end
    if query.month is not None:
        start, end = month_bounds(parse_month(query.month))
    elif end is not None:
        end = end + timedelta(days=1)
    return TransactionFilter(query.kind, query.category, start, end, query.q)


class TransactionService:
    def __init__(self, repository: TransactionRepository) -> None:
        self.repository = repository

    def create(self, user_id: int, data: TransactionCreate) -> TransactionOut:
        check_category(data.kind, data.category)
        record = self.repository.add(
            NewTransaction(
                user_id=user_id,
                kind=data.kind,
                category=data.category,
                amount_paise=to_paise(data.amount),
                occurred_on=data.occurred_on,
                note=data.note,
            )
        )
        return to_out(record)

    def get(self, user_id: int, transaction_id: int) -> TransactionOut:
        return to_out(self._get_record(user_id, transaction_id))

    def search(self, user_id: int, query: TransactionQuery) -> TransactionPage:
        records, total = self.repository.search(
            user_id, to_filter(query), sort=query.sort, limit=query.limit, offset=query.offset
        )
        return TransactionPage(
            items=[to_out(r) for r in records],
            total=total,
            limit=query.limit,
            offset=query.offset,
        )

    def update(
        self, user_id: int, transaction_id: int, changes: TransactionUpdate
    ) -> TransactionOut:
        """Merge only the fields the client sent, then check the rules on the RESULT.

        Example: the stored row is expense/food. PATCH {"kind": "income"} alone would give
        income/food, which is invalid, so it is refused even though "income" is a valid kind.
        """
        current = self._get_record(user_id, transaction_id)
        sent = changes.model_dump(exclude_unset=True)  # only fields present in the JSON
        if "amount" in sent:
            sent["amount_paise"] = to_paise(sent.pop("amount"))
        updated = replace(current, **sent)
        check_category(updated.kind, updated.category)
        saved = self.repository.save(updated)
        if saved is None:  # deleted by another request between our read and our write
            raise NotFoundError(f"Transaction {transaction_id} not found")
        return to_out(saved)

    def delete(self, user_id: int, transaction_id: int) -> None:
        if not self.repository.delete(user_id, transaction_id):
            raise NotFoundError(f"Transaction {transaction_id} not found")

    def _get_record(self, user_id: int, transaction_id: int) -> TransactionRecord:
        """Someone else's transaction is "not found" (404), not "forbidden" (403):
        a 403 would confirm that transaction 42 exists."""
        record = self.repository.get(user_id, transaction_id)
        if record is None:
            raise NotFoundError(f"Transaction {transaction_id} not found")
        return record


def spent_by_category(totals: list[CategoryTotal]) -> dict[Category, int]:
    return {t.category: t.total_paise for t in totals if t.kind is Kind.EXPENSE}


def budget_out(budget: BudgetRecord, spent_paise: int) -> BudgetOut:
    remaining = budget.limit_paise - spent_paise
    return BudgetOut(
        month=month_text(budget.month),
        category=budget.category,
        limit=Money.of(budget.limit_paise),
        spent=Money.of(spent_paise),
        remaining=Money.of(remaining),
        percent_used=spent_paise * 100 // budget.limit_paise,  # integer maths, no float
        exceeded=remaining < 0,
    )


class BudgetService:
    def __init__(self, storage: Storage, today: Today = date.today) -> None:
        self.storage = storage
        self.today = today

    def month_or_current(self, month: str | None) -> date:
        return parse_month(month) if month is not None else month_of(self.today())

    def put(
        self, user_id: int, month: str, category: Category, data: BudgetIn
    ) -> tuple[BudgetOut, bool]:
        """Create or replace. Returns (budget with spending so far, created?)."""
        check_budget_category(category)
        record = BudgetRecord(user_id, parse_month(month), category, to_paise(data.limit))
        created = self.storage.budgets.put(record)
        totals = self.storage.transactions.totals(user_id, *month_bounds(record.month))
        spent = spent_by_category(totals)
        return budget_out(record, spent.get(category, 0)), created

    def for_month(self, user_id: int, month: str | None) -> list[BudgetOut]:
        first_day = self.month_or_current(month)
        totals = self.storage.transactions.totals(user_id, *month_bounds(first_day))
        return self.statuses(user_id, first_day, totals)

    def statuses(
        self, user_id: int, first_day: date, totals: list[CategoryTotal]
    ) -> list[BudgetOut]:
        spent = spent_by_category(totals)
        return [
            budget_out(b, spent.get(b.category, 0))
            for b in self.storage.budgets.for_month(user_id, first_day)
        ]

    def delete(self, user_id: int, month: str, category: Category) -> None:
        if not self.storage.budgets.delete(user_id, parse_month(month), category):
            raise NotFoundError(f"No {category.value} budget for {month}")


def by_category(totals: list[CategoryTotal], kind: Kind) -> list[CategoryTotalOut]:
    rows = sorted(
        (t for t in totals if t.kind is kind), key=lambda t: (-t.total_paise, t.category.value)
    )
    return [CategoryTotalOut(category=t.category, total=Money.of(t.total_paise), count=t.count)
            for t in rows]  # fmt: skip


class ReportService:
    def __init__(self, storage: Storage, budgets: BudgetService) -> None:
        self.storage = storage
        self.budgets = budgets

    def month_summary(self, user_id: int, month: str | None) -> MonthSummary:
        """ONE totals query (GROUP BY kind, category) feeds every number on this page."""
        first_day = self.budgets.month_or_current(month)
        totals = self.storage.transactions.totals(user_id, *month_bounds(first_day))
        income = sum(t.total_paise for t in totals if t.kind is Kind.INCOME)
        expense = sum(t.total_paise for t in totals if t.kind is Kind.EXPENSE)
        return MonthSummary(
            month=month_text(first_day),
            income=Money.of(income),
            expense=Money.of(expense),
            balance=Money.of(income - expense),
            transaction_count=sum(t.count for t in totals),
            income_by_category=by_category(totals, Kind.INCOME),
            expense_by_category=by_category(totals, Kind.EXPENSE),
            budgets=self.budgets.statuses(user_id, first_day, totals),
        )


WRONG_LOGIN = "Incorrect email or password"


class AuthService:
    def __init__(self, storage: Storage, hasher: PasswordHash, tokens: TokenService) -> None:
        self.storage = storage
        self.hasher = hasher
        self.tokens = tokens
        # Hashed once, used when the email is unknown (see login).
        self._dummy_hash = hasher.hash("not-a-real-password")

    def register(self, data: UserCreate) -> UserOut:
        email = data.email.lower()  # Sri@Example.com and sri@example.com are one account
        password_hash = self.hasher.hash(data.password.get_secret_value())
        user = self.storage.users.add(email, password_hash)
        if user is None:
            raise ConflictError("An account with this email already exists")
        return UserOut(id=user.id, email=user.email)

    def login(self, email: str, password: str) -> tuple[str, int]:
        """(token, seconds until it expires). Same answer for "no such email" and "wrong
        password", and the same TIME too: for an unknown email we still verify against a
        dummy hash, so an attacker cannot learn which emails have accounts by timing us."""
        user = self.storage.users.by_email(email.strip().lower())
        password_ok = self.hasher.verify(password, user.password_hash if user else self._dummy_hash)
        if user is None or not password_ok:
            raise AuthError(WRONG_LOGIN)
        return self.tokens.issue(user.id), int(self.tokens.lifetime.total_seconds())

    def current_user(self, token: str | None) -> UserRecord:
        if token is None:
            raise AuthError("Not logged in. Send 'Authorization: Bearer <token>'.")
        user = self.storage.users.get(self.tokens.user_id(token))
        if user is None:  # a valid token for an account that no longer exists
            raise AuthError("Invalid login token")
        return user
