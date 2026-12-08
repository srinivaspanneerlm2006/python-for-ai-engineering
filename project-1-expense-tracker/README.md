# Expense Tracker

Project 1 of my [*Python for AI Engineering*](../README.md) roadmap. A command-line + local web UI personal finance
tracker: income/expenses, categories, monthly reports, budgets, CSV import/export,
JSON backup/restore, month-vs-month reports and Google Pay statement (PDF) import.
Standard library only at runtime, except **pypdf** (reads GPay statement PDFs).

## Setup
```
uv sync                         # create .venv and install dev tools from uv.lock
uv run expense-tracker --help
```

## Usage
```
expense-tracker ui                            # animated web dashboard in your browser
expense-tracker add income 50000 salary --date 2026-12-01 --note "Dec salary"
expense-tracker add expense 120.50 food --note lunch          # date defaults to today
expense-tracker add income 18500 "export business"            # spaces/hyphens/underscores all work
expense-tracker categories                    # income vs expense categories
expense-tracker list --month 2026-12          # also: --kind, --category, --from, --to
expense-tracker edit 2 --amount 150
expense-tracker delete 2
expense-tracker budget food 3000              # current month; or --month 2026-12
expense-tracker summary                       # totals, by category, budget status
expense-tracker monthly --year 2026
expense-tracker trend --category rent         # 12-month bar graph; or --keyword tea, --months 6
expense-tracker import-gpay statement.pdf     # review unknown payees, then import (--yes: no questions)
expense-tracker rules                         # remembered payee -> category; --add KEYWORD CAT, --delete KEYWORD
expense-tracker export out.csv  |  import in.csv
expense-tracker backup b.json   |  restore b.json --yes
```
Prefix with `uv run` while developing. Data lives in
`~/.local/share/expense-tracker/expenses.db` (override with `--db` or `EXPENSE_TRACKER_DB`);
a log file sits next to it.

CSV format: `date,kind,category,amount,note` (e.g. `2026-12-02,expense,food,120.50,lunch`).
Re-importing the same file is safe: identical rows are skipped as duplicates.

Categories: income = salary, freelance, export_business, scrap_business, research_paper,
interest, gift, refund; expense = food, transport, rent, bills, shopping, health, education,
entertainment; `other` fits both. A wrong pair (e.g. income + food) is rejected by the model
and by a database trigger.

GPay import: "Paid to X" becomes an expense, "Received from X" income, self transfers are
skipped. Each row's note is `payee · UPI <transaction id>`, so importing the same statement
twice adds nothing. Categories come from your remembered rules first, then a small built-in
keyword list (swiggy -> food, rapido -> transport, ...); anything else is shown for review.
The parser was written against the usual statement layout. If your PDF reads 0 payments,
the layout differs: the regular expressions live in `gpay.py`.

## Architecture
```
cli.py         argparse commands, printing, exit codes
   ↓
service.py     use cases: text -> models, edit rules, reports for a month
   ↓                 ↘ reports.py   pure calculations (totals, by month, budgets)
repository.py  SQL (sqlite3), transactions, constraints      transfer.py  CSV / JSON
                                                              gpay.py      PDF text -> payments
   ↓
SQLite file
models.py (Transaction, Budget, Kind, Category) and money.py (Decimal -> paise) are used by all layers.
web/server.py  local JSON API (stdlib http.server) used by web/static/ (HTML/CSS/JS, no libraries).
               It calls the same ExpenseService as the CLI.
```

## Quality checks
```
uv run pytest            # 143 tests
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # strict type check
```

## Learning guide
- [docs/Expense_Tracker_Project1_Complete_Guide.pdf](docs/Expense_Tracker_Project1_Complete_Guide.pdf):
  beginner-friendly, top-to-bottom explanation (Tanglish), with UI screenshots
- [docs/PROJECT1_GUIDE.md](docs/PROJECT1_GUIDE.md): code-level deep dive of every module and concept
