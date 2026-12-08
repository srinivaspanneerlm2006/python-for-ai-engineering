"""Command-line interface (argparse). The only module that prints.

    expense-tracker add expense 120.50 food --note lunch
    expense-tracker list --month 2026-12
    expense-tracker summary
    expense-tracker --help            (every command also has --help)

Flow:  argv -> argparse -> handler function -> ExpenseService -> SQLiteRepository
Exit codes: 0 = ok, 1 = our error (bad input, missing file...), 2 = bad command syntax.
"""

import argparse
import logging
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from expense_tracker import transfer
from expense_tracker.config import configure_logging, default_db_path
from expense_tracker.errors import DataFileError, ExpenseTrackerError, ValidationError
from expense_tracker.models import Category, Kind, Transaction, categories_for, parse_choice
from expense_tracker.money import format_paise
from expense_tracker.repository import SQLiteRepository
from expense_tracker.service import ExpenseService, ImportCandidate, ImportChoice

logger = logging.getLogger(__name__)

KIND_CHOICES = [k.value for k in Kind]
INCOME_CATEGORIES = ", ".join(c.value for c in categories_for(Kind.INCOME))
EXPENSE_CATEGORIES = ", ".join(c.value for c in categories_for(Kind.EXPENSE))
CATEGORY_HELP = f"income: {INCOME_CATEGORIES} | expense: {EXPENSE_CATEGORIES}"

# Every handler has this shape: takes the service and parsed args, prints, returns nothing.
Handler = Callable[[ExpenseService, argparse.Namespace], None]


# ---------------- output helpers ----------------


def format_transaction(tx: Transaction) -> str:
    sign = "+" if tx.kind is Kind.INCOME else "-"
    amount = f"{sign}{format_paise(tx.amount_paise)}"
    note = f"  {tx.note}" if tx.note else ""
    return f"#{tx.id:<4} {tx.occurred_on}  {tx.kind:<7}  {tx.category.label:<15} {amount:>14}{note}"


def print_summary_lines(income: int, expense: int) -> None:
    print(f"  Income : {format_paise(income):>14}")
    print(f"  Expense: {format_paise(expense):>14}")
    print(f"  Balance: {format_paise(income - expense):>14}")


# ---------------- command handlers ----------------


def cmd_add(service: ExpenseService, args: argparse.Namespace) -> None:
    tx = service.add(args.kind, args.amount, args.category, args.date, args.note)
    print(f"Saved: {format_transaction(tx)}")


def cmd_categories(service: ExpenseService, args: argparse.Namespace) -> None:
    for kind in Kind:
        print(f"{kind.capitalize()} categories:")
        for category in categories_for(kind):
            shared = "  (income and expense)" if category.applies_to == "both" else ""
            print(f"  {category.value}{shared}")


def cmd_list(service: ExpenseService, args: argparse.Namespace) -> None:
    txs = service.transactions(
        kind=args.kind,
        category=args.category,
        start=args.start,
        end=args.end,
        month=args.month,
    )
    if not txs:
        print("No transactions found.")
        return
    for tx in txs:
        print(format_transaction(tx))
    income = sum(tx.amount_paise for tx in txs if tx.kind is Kind.INCOME)
    expense = sum(tx.amount_paise for tx in txs if tx.kind is Kind.EXPENSE)
    print(f"\n{len(txs)} transaction(s)")
    print_summary_lines(income, expense)


def cmd_edit(service: ExpenseService, args: argparse.Namespace) -> None:
    tx = service.edit(
        args.id,
        kind=args.kind,
        amount=args.amount,
        category=args.category,
        date_text=args.date,
        note=args.note,
    )
    print(f"Updated: {format_transaction(tx)}")


def cmd_delete(service: ExpenseService, args: argparse.Namespace) -> None:
    service.delete(args.id)
    print(f"Deleted transaction #{args.id}")


def cmd_summary(service: ExpenseService, args: argparse.Namespace) -> None:
    report = service.month_report(args.month)
    print(f"Summary for {report.month}")
    print_summary_lines(report.summary.income_paise, report.summary.expense_paise)

    if report.income_by_category:
        print("\nIncome by source")
        for category, paise in report.income_by_category.items():
            print(f"  {category.label:<15} {format_paise(paise):>14}")

    if report.spending_by_category:
        print("\nSpending by category")
        for category, paise in report.spending_by_category.items():
            print(f"  {category.label:<15} {format_paise(paise):>14}")

    if report.budgets:
        print("\nBudgets")
        for status in report.budgets:
            flag = "EXCEEDED" if status.exceeded else "ok"
            print(
                f"  {status.category.label:<15} limit {format_paise(status.limit_paise):>12}"
                f"  spent {format_paise(status.spent_paise):>12}"
                f"  remaining {format_paise(status.remaining_paise):>12}"
                f"  {status.percent_used:>3}%  {flag}"
            )


def cmd_monthly(service: ExpenseService, args: argparse.Namespace) -> None:
    overview = service.monthly_overview(args.year)
    if not overview:
        print("No transactions found.")
        return
    print(f"{'Month':<8} {'Income':>14} {'Expense':>14} {'Balance':>14}")
    for month, s in overview.items():
        print(
            f"{month:<8} {format_paise(s.income_paise):>14}"
            f" {format_paise(s.expense_paise):>14} {format_paise(s.balance_paise):>14}"
        )


def text_bar(value: int, maximum: int, width: int = 30) -> str:
    """A bar made of block characters: a tiny chart that works in any terminal."""
    if maximum <= 0 or value <= 0:
        return ""
    return "█" * max(1, round(value * width / maximum))


def cmd_trend(service: ExpenseService, args: argparse.Namespace) -> None:
    trends = service.trends(args.to, args.months, args.keyword)
    if args.category:
        category = parse_choice(Category, args.category, "category")
        title = f"{category.label.capitalize()} ({category.applies_to})"
        values = [t.by_category.get(category, 0) for t in trends]
    else:
        title = f"Notes containing '{args.keyword}' (expense)"
        values = [t.keyword_expense_paise for t in trends]
    print(f"{title} · {trends[0].month} to {trends[-1].month}\n")
    biggest = max(values)
    for trend, value in zip(trends, values, strict=True):
        print(f"  {trend.month}  {format_paise(value):>14}  {text_bar(value, biggest)}")
    total = sum(values)
    print(f"\n  Total {format_paise(total)} · average {format_paise(total // len(values))}/month")


def cmd_budget_set(service: ExpenseService, args: argparse.Namespace) -> None:
    budget = service.set_budget(args.category, args.amount, args.month)
    print(
        f"Budget for {budget.category.label} in {budget.month}: {format_paise(budget.limit_paise)}"
    )


def cmd_export(service: ExpenseService, args: argparse.Namespace) -> None:
    count = transfer.export_csv(service.transactions(), args.file)
    print(f"Exported {count} transaction(s) to {args.file}")


def cmd_import(service: ExpenseService, args: argparse.Namespace) -> None:
    result = transfer.import_csv(service.repository, args.file)
    print(
        f"Imported {result.imported}, skipped {result.duplicates} duplicate(s), "
        f"{len(result.errors)} invalid row(s)"
    )
    for line, message in result.errors:
        print(f"  line {line}: {message}")


def _ask(prompt: str) -> str:
    """input(), but Ctrl+D / closed stdin becomes a clear error instead of a traceback."""
    try:
        return input(prompt).strip()
    except EOFError:
        raise ValidationError(
            "No answer given. Re-run with --yes to import without questions"
        ) from None


def _review_unknown(candidates: list[ImportCandidate]) -> dict[tuple[str, Kind], Category]:
    """Ask once per payee (not once per row) for rows no rule could categorise."""
    groups: dict[tuple[str, Kind], list[ImportCandidate]] = {}
    for c in candidates:
        if c.source == "none" and not c.duplicate:
            groups.setdefault((c.entry.payee, c.entry.kind), []).append(c)
    if not groups:
        return {}
    print(f"\n{len(groups)} payee(s) need a category (Enter = other):")
    answers: dict[tuple[str, Kind], Category] = {}
    for (payee, kind), rows in groups.items():
        allowed = ", ".join(c.value for c in categories_for(kind))
        total = format_paise(sum(r.entry.amount_paise for r in rows))
        print(f"\n  {payee}  ·  {kind} ×{len(rows)}  ·  {total}\n  ({allowed})")
        while True:
            text = _ask("  category: ") or "other"
            try:
                category = parse_choice(Category, text, "category")
            except ValidationError as error:
                print(f"  {error}")
                continue
            if category.applies_to not in ("both", kind.value):
                print(f"  '{category.label}' is not an {kind} category")
                continue
            answers[(payee, kind)] = category
            break
    return answers


def cmd_import_gpay(service: ExpenseService, args: argparse.Namespace) -> None:
    try:
        pdf_bytes = args.file.read_bytes()
    except OSError as error:
        raise DataFileError(f"Cannot read {args.file}: {error.strerror}") from None
    preview = service.preview_gpay(pdf_bytes)
    print(f"Found {len(preview.candidates)} payment(s) in {args.file.name}\n")
    for c in preview.candidates:
        e = c.entry
        signed = format_paise(e.amount_paise if e.kind is Kind.INCOME else -e.amount_paise)
        status = (
            "already imported"
            if c.duplicate
            else {"rule": "your rule", "builtin": "guess", "none": "NEEDS REVIEW"}[c.source]
        )
        print(
            f"  {e.occurred_on}  {signed:>14}  {e.payee[:28]:<28}  {c.category.label:<15} {status}"
        )
    if preview.self_transfers or preview.unreadable:
        print(
            f"\n  Skipped: {preview.self_transfers} self transfer(s), "
            f"{preview.unreadable} unreadable row(s)"
        )

    answers = {} if args.yes else _review_unknown(preview.candidates)
    choices = [
        ImportChoice(c.entry, answers.get((c.entry.payee, c.entry.kind), c.category))
        for c in preview.candidates
        if not c.duplicate
    ]
    if not choices:
        print("\nNothing new to import.")
        return
    if not args.yes and _ask(f"\nImport {len(choices)} transaction(s)? [y/N] ").lower() != "y":
        print("Cancelled. Nothing was saved.")
        return
    result = service.import_gpay(choices, remember=not args.no_remember)
    print(
        f"Imported {result.imported}, skipped {result.duplicates} duplicate(s), "
        f"remembered {result.rules_saved} payee rule(s)"
    )


def cmd_rules(service: ExpenseService, args: argparse.Namespace) -> None:
    if args.add:
        rule = service.set_rule(*args.add)
        print(f"Saved rule: '{rule.keyword}' -> {rule.category.label}")
    elif args.delete:
        service.delete_rule(args.delete)
        print(f"Deleted rule '{args.delete}'")
    rules = service.rules()
    if not rules:
        print("No rules yet. They are saved when you import a GPay statement.")
    for rule in rules:
        print(f"  {rule.keyword:<40} -> {rule.category.label}")


def cmd_backup(service: ExpenseService, args: argparse.Namespace) -> None:
    n_tx, n_budgets = transfer.backup_json(service.repository, args.file)
    print(f"Backed up {n_tx} transaction(s) and {n_budgets} budget(s) to {args.file}")


def cmd_ui(service: ExpenseService, args: argparse.Namespace) -> None:
    from expense_tracker.web.server import run_server  # imported only when needed

    run_server(args.db_path, args.port, open_browser=not args.no_browser)


def cmd_restore(service: ExpenseService, args: argparse.Namespace) -> None:
    if not args.yes:
        raise ValidationError("restore REPLACES all current data. Re-run with --yes to confirm")
    n_tx, n_budgets = transfer.restore_json(service.repository, args.file)
    print(f"Restored {n_tx} transaction(s) and {n_budgets} budget(s) from {args.file}")


# ---------------- argument parser ----------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="expense-tracker", description="Track income, expenses and budgets."
    )
    parser.add_argument(
        "--db",
        type=Path,
        help="database file (default: $EXPENSE_TRACKER_DB or ~/.local/share/expense-tracker/)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add_command(name: str, handler: Handler, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text, description=help_text)
        sub.set_defaults(handler=handler)  # args.handler tells main() what to run
        return sub

    p = add_command("add", cmd_add, "Add an income or expense")
    p.add_argument("kind", type=str.lower, choices=KIND_CHOICES)
    p.add_argument("amount", help="e.g. 120.50")
    p.add_argument("category", help=CATEGORY_HELP)
    p.add_argument("--date", default="", help="YYYY-MM-DD (default: today)")
    p.add_argument("--note", default="")

    add_command("categories", cmd_categories, "Show income and expense categories")

    p = add_command("list", cmd_list, "List transactions")
    p.add_argument("--kind", type=str.lower, choices=KIND_CHOICES)
    p.add_argument("--category", help=CATEGORY_HELP)
    period = p.add_mutually_exclusive_group()
    period.add_argument("--month", help="YYYY-MM")
    period.add_argument("--from", dest="start", help="start date YYYY-MM-DD (inclusive)")
    p.add_argument("--to", dest="end", help="end date YYYY-MM-DD (inclusive)")

    p = add_command("edit", cmd_edit, "Change fields of a transaction")
    p.add_argument("id", type=int)
    p.add_argument("--kind", type=str.lower, choices=KIND_CHOICES)
    p.add_argument("--amount")
    p.add_argument("--category", help=CATEGORY_HELP)
    p.add_argument("--date")
    p.add_argument("--note")

    p = add_command("delete", cmd_delete, "Delete a transaction")
    p.add_argument("id", type=int)

    p = add_command("summary", cmd_summary, "Month summary: totals, categories, budgets")
    p.add_argument("--month", help="YYYY-MM (default: current month)")

    p = add_command("monthly", cmd_monthly, "Income/expense/balance per month")
    p.add_argument("--year", type=int)

    p = add_command("budget", cmd_budget_set, "Set a monthly budget for a category")
    p.add_argument("category", help=CATEGORY_HELP)
    p.add_argument("amount", help="limit, e.g. 5000")
    p.add_argument("--month", help="YYYY-MM (default: current month)")

    p = add_command("trend", cmd_trend, "Month-by-month graph for one category or a note keyword")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--category", help=CATEGORY_HELP)
    what.add_argument("--keyword", help="match notes, e.g. tea")
    p.add_argument("--to", help="last month YYYY-MM (default: current month)")
    p.add_argument("--months", type=int, default=12, help="how many months (default: %(default)s)")

    p = add_command("export", cmd_export, "Export all transactions to CSV")
    p.add_argument("file", type=Path)

    p = add_command("import", cmd_import, "Import transactions from CSV")
    p.add_argument("file", type=Path)

    p = add_command("import-gpay", cmd_import_gpay, "Import a Google Pay statement PDF")
    p.add_argument("file", type=Path)
    p.add_argument("--yes", action="store_true", help="no questions: unknown payees -> other")
    p.add_argument("--no-remember", action="store_true", help="do not save payee rules")

    p = add_command("rules", cmd_rules, "Show/edit payee -> category rules for GPay import")
    change = p.add_mutually_exclusive_group()
    change.add_argument("--add", nargs=2, metavar=("KEYWORD", "CATEGORY"))
    change.add_argument("--delete", metavar="KEYWORD")

    p = add_command("backup", cmd_backup, "Save all data to a JSON backup file")
    p.add_argument("file", type=Path)

    p = add_command("restore", cmd_restore, "Replace all data with a JSON backup")
    p.add_argument("file", type=Path)
    p.add_argument("--yes", action="store_true", help="confirm replacing all data")

    p = add_command("ui", cmd_ui, "Open the web dashboard in your browser")
    p.add_argument("--port", type=int, default=8765, help="default: %(default)s")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser tab")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. argv=None means 'use sys.argv'; tests pass a list instead."""
    parser = build_parser()
    args = parser.parse_args(argv)  # bad syntax -> prints usage, SystemExit(2)

    db_path: Path = args.db or default_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    args.db_path = db_path
    configure_logging(db_path.with_name(db_path.name + ".log"), verbose=args.verbose)
    logger.debug("Command %s, database %s", args.command, db_path)

    try:
        with SQLiteRepository(db_path) as repository:
            args.handler(ExpenseService(repository), args)
    except ExpenseTrackerError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        logger.exception("Database failure")  # full traceback goes to the log file
        print(f"Database error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0
