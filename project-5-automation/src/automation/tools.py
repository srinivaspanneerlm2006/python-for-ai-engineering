"""The agent's tools: what it may do with your expenses, and nothing else.

    LLM says: {"name": "add_transaction", "args": {"kind": "expense", "amount": 250, ...}}
                 │
                 ▼  call_tool()
    1. known tool?          no  -> error message ("unknown tool ... use one of ...")
    2. args valid? (Pydantic) no -> error message naming each bad field
    3. run it on the Expense API -> result as compact JSON
                                 -> API said no (422, 404) -> error message with its reason
    Only "cannot reach the API" and "the agent's login was refused" are raised: the model
    cannot fix either by trying again, a person has to.

Errors become MESSAGES, not exceptions, because the model can recover from them: told
"category 'groceries' is not valid, use one of food, ...", it calls again correctly.

READ tools run freely. WRITE tools change your data: from M3 on, the graph stops before
each one and asks you (Telegram button), showing `preview()`: one plain sentence, with
the real record for deletes, so you approve what will actually happen.

Descriptions and field descriptions are the model's ONLY manual for these tools: they are
written for the model, precise about formats ("YYYY-MM", amounts in rupees).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    WithJsonSchema,
)  # fmt: skip

from automation.expense_client import (
    MONTH,
    ApiLoginFailed,
    ApiProblem,
    ApiUnavailable,
    ExpenseClient,
    Sort,
    Transaction,
    TransactionQuery,
)  # fmt: skip

SORTS: dict[str, Sort] = {"newest": "-occurred_on", "oldest": "occurred_on", "largest": "-amount",
         "smallest": "amount"}  # fmt: skip


def _no_float_noise(value: object) -> object:
    """LLMs send amounts as JSON numbers: 250.1 is the float 250.0999...; via str() it
    is exactly "250.1" again before it becomes a Decimal."""
    return str(value) if isinstance(value, float) else value


def _month(value: object) -> object:
    if isinstance(value, str) and not MONTH.fullmatch(value.strip()):
        raise ValueError("must be a month like 2026-12 (YYYY-MM)")
    return value.strip() if isinstance(value, str) else value


Amount = Annotated[
    Decimal,
    BeforeValidator(_no_float_noise),
    Field(gt=0, max_digits=15, decimal_places=2),
    # What the MODEL sees: a plain number. (Pydantic's Decimal schema is "number or
    # string with a pattern": correct, but needlessly hard for a model.)
    WithJsonSchema({"type": "number", "description": "In rupees, e.g. 250 or 99.50"}),
]
Month = Annotated[str, BeforeValidator(_month), Field(description="YYYY-MM, e.g. 2026-12")]
Kind = Literal["income", "expense"]
Note = Annotated[str, Field(max_length=200, description="Short free text, e.g. 'lunch'")]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt argument is an error, not ignored


class NoArgs(Args):
    pass


class FindTransactions(Args):
    month: Month | None = Field(None, description="Only this month, YYYY-MM")
    kind: Kind | None = None
    category: str | None = Field(None, description="A category value from list_categories")
    text: str | None = Field(None, min_length=1, max_length=100, description="Words in the note")
    sort: Literal["newest", "oldest", "largest", "smallest"] = "newest"
    limit: int = Field(10, ge=1, le=50, description="How many to return (max 50)")


class MonthArg(Args):
    month: Month | None = Field(None, description="YYYY-MM; leave out for the current month")


class AddTransaction(Args):
    kind: Kind
    amount: Amount
    category: str = Field(description="A category value from list_categories that fits the kind")
    occurred_on: date | None = Field(None, description="YYYY-MM-DD; leave out for today")
    note: Note = ""


class UpdateTransaction(Args):
    id: int = Field(ge=1, description="The transaction id (find it with find_transactions)")
    kind: Kind | None = None
    amount: Amount | None = None
    category: str | None = None
    occurred_on: date | None = None
    note: Note | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude={"id"}, exclude_none=True)


class TransactionId(Args):
    id: int = Field(ge=1, description="The transaction id (find it with find_transactions)")


class SetBudget(Args):
    month: Month
    category: str = Field(description="An expense category value from list_categories")
    limit: Amount


class BudgetKey(Args):
    month: Month
    category: str


# ---------- what each tool does ----------


def _row(t: Transaction) -> dict[str, Any]:
    return {"id": t.id, "date": t.occurred_on.isoformat(), "kind": t.kind,
            "category": t.category, "amount": str(t.amount), "note": t.note}  # fmt: skip


def _list_categories(api: ExpenseClient, args: NoArgs) -> Any:
    found: dict[str, list[str]] = {"expense": [], "income": []}
    for c in api.categories():
        for kind in ("expense", "income"):
            if c.applies_to in (kind, "both"):
                found[kind].append(c.value)
    return found


def _find(api: ExpenseClient, args: FindTransactions) -> Any:
    query = TransactionQuery(month=args.month, kind=args.kind, category=args.category,
                             q=args.text, sort=SORTS[args.sort], limit=args.limit)  # fmt: skip
    page = api.transactions(query)
    return {"total": page.total, "shown": len(page.items),
            "transactions": [_row(t) for t in page.items]}  # fmt: skip


def _summary(api: ExpenseClient, args: MonthArg) -> Any:
    s = api.month_summary(args.month)
    return {
        "month": s.month, "income": str(s.income), "expense": str(s.expense),
        "balance": str(s.balance), "transactions": s.transaction_count,
        "expense_by_category": {c.category: str(c.total) for c in s.expense_by_category},
        "income_by_category": {c.category: str(c.total) for c in s.income_by_category},
        "budgets": [_budget(b) for b in s.budgets],
    }  # fmt: skip


def _budget(b: Any) -> dict[str, Any]:
    return {"category": b.category, "limit": str(b.limit), "spent": str(b.spent),
            "remaining": str(b.remaining), "percent_used": b.percent_used,
            "exceeded": b.exceeded}  # fmt: skip


def _budgets(api: ExpenseClient, args: MonthArg) -> Any:
    return [_budget(b) for b in api.budgets(args.month)]


def _add(api: ExpenseClient, args: AddTransaction) -> Any:
    created = api.add_transaction(args.kind, args.amount, args.category, args.occurred_on,
                                  args.note)  # fmt: skip
    return {"added": _row(created)}


def _update(api: ExpenseClient, args: UpdateTransaction) -> Any:
    if not args.changes():
        raise ApiProblem(422, "/tool/no-changes", "Nothing to change",
                         "Give at least one field to change")  # fmt: skip
    return {"updated": _row(api.update_transaction(args.id, args.changes()))}


def _delete(api: ExpenseClient, args: TransactionId) -> Any:
    api.delete_transaction(args.id)
    return {"deleted": args.id}


def _set_budget(api: ExpenseClient, args: SetBudget) -> Any:
    return {"budget": _budget(api.set_budget(args.month, args.category, args.limit))}


def _remove_budget(api: ExpenseClient, args: BudgetKey) -> Any:
    api.remove_budget(args.month, args.category)
    return {"removed": {"month": args.month, "category": args.category}}


# ---------- previews: what the person approves ----------


def rupees(amount: Decimal) -> str:
    """₹1,250.50; a negative amount as -₹50.00 (not ₹-50.00)."""
    sign = "-" if amount < 0 else ""
    return f"{sign}₹{abs(amount):,.2f}"


def _describe(t: Transaction) -> str:
    note = f" · {t.note}" if t.note else ""
    return f"{t.kind} #{t.id}: {rupees(t.amount)} · {t.category} · {t.occurred_on}{note}"


def _preview_add(api: ExpenseClient, a: AddTransaction) -> str:
    when = a.occurred_on.isoformat() if a.occurred_on else f"today ({date.today()})"
    note = f" · {a.note}" if a.note else ""
    return f"Add {a.kind} {rupees(a.amount)} · {a.category} · {when}{note}"


def _preview_update(api: ExpenseClient, a: UpdateTransaction) -> str:
    current = api.transaction(a.id)
    changes = ", ".join(f"{k} → {rupees(v) if k == 'amount' else v}"
                        for k, v in a.changes().items())  # fmt: skip
    return f"Change {_describe(current)}\n   to: {changes or 'nothing'}"


def _preview_delete(api: ExpenseClient, a: TransactionId) -> str:
    return f"Delete {_describe(api.transaction(a.id))}"


def _preview_budget(api: ExpenseClient, a: SetBudget) -> str:
    return f"Set the {a.category} budget for {a.month} to {rupees(a.limit)}"


def _preview_remove_budget(api: ExpenseClient, a: BudgetKey) -> str:
    return f"Remove the {a.category} budget for {a.month}"


# ---------- the registry ----------


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[Args]
    run: Callable[[ExpenseClient, Any], Any]
    writes: bool = False
    preview: Callable[[ExpenseClient, Any], str] | None = None

    def schema(self) -> dict[str, Any]:
        return self.args.model_json_schema()

    def spec(self) -> dict[str, Any]:
        """The declaration the model sees (OpenAI-style function format; LangChain turns
        it into a Gemini FunctionDeclaration). Without `title` and `additionalProperties`:
        Gemini ignores them; extra arguments are still refused by Pydantic."""
        parameters = {k: v for k, v in self.schema().items()
                      if k not in ("title", "additionalProperties")}  # fmt: skip
        function = {"name": self.name, "description": self.description, "parameters": parameters}
        return {"type": "function", "function": function}


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("list_categories", "The valid category values for expenses and for income. Call it "
         "before adding or changing a transaction if you are unsure of a category.",
         NoArgs, _list_categories),
    Tool("find_transactions", "Search transactions: by month, kind, category, words in the "
         "note; sorted newest, oldest, largest or smallest. Returns ids for changes.",
         FindTransactions, _find),
    Tool("month_summary", "Income, expense, balance, totals per category and budget status "
         "for one month.", MonthArg, _summary),
    Tool("budget_status", "Each budget of a month with spent, remaining, percent used and "
         "whether it is exceeded.", MonthArg, _budgets),
    Tool("add_transaction", "Record a new income or expense. Needs the person's approval.",
         AddTransaction, _add, writes=True, preview=_preview_add),
    Tool("update_transaction", "Change fields of one transaction (only the ones given). "
         "Needs the person's approval.", UpdateTransaction, _update, writes=True,
         preview=_preview_update),
    Tool("delete_transaction", "Delete one transaction for good. Needs the person's approval.",
         TransactionId, _delete, writes=True, preview=_preview_delete),
    Tool("set_budget", "Create or change a monthly budget for an expense category. Needs the "
         "person's approval.", SetBudget, _set_budget, writes=True, preview=_preview_budget),
    Tool("remove_budget", "Remove a monthly budget. Needs the person's approval.", BudgetKey,
         _remove_budget, writes=True, preview=_preview_remove_budget),
]}  # fmt: skip


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: Any  # JSON-able: the result, or {"error": "..."}

    def text(self) -> str:
        """What the model reads back: compact JSON (fewer tokens than pretty JSON)."""
        return json.dumps(self.content, ensure_ascii=False, separators=(",", ":"), default=str)


class ToolArgsError(ValueError):
    pass


def parse_args(name: str, raw: dict[str, Any]) -> tuple[Tool, Args]:
    """Find the tool and validate its arguments, or raise ToolArgsError with a message
    the model can act on."""
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolArgsError(f"Unknown tool {name!r}. Use one of: {', '.join(TOOLS)}.")
    try:
        return tool, tool.args.model_validate(raw)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: "
            f"{str(e['msg']).removeprefix('Value error, ')}"
            for e in error.errors()
        )
        raise ToolArgsError(f"Invalid arguments for {name}: {problems}") from error


def call_tool(api: ExpenseClient, name: str, raw: dict[str, Any]) -> ToolResult:
    try:
        tool, args = parse_args(name, raw)
        return ToolResult(True, tool.run(api, args))
    except ToolArgsError as error:
        return ToolResult(False, {"error": str(error)})
    except ApiLoginFailed:
        raise  # a wrong password is for the person to fix, not the model
    except ApiProblem as problem:  # the API refused: wrong category, not found, ...
        return ToolResult(False, {"error": f"The Expense API refused: {problem.message}",
                                  "status": problem.status})  # fmt: skip
    except ApiUnavailable:
        raise  # the model cannot fix a server that is down: stop and tell the person


def preview(api: ExpenseClient, name: str, raw: dict[str, Any]) -> str:
    """The sentence a person approves before a write tool runs."""
    tool, args = parse_args(name, raw)
    if tool.preview is None:
        return f"{name}({json.dumps(raw)})"
    return tool.preview(api, args)
