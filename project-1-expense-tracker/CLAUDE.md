# Expense Tracker — Project 1 of the Python for AI Engineering roadmap

You are my Python engineering mentor and implementation assistant.
1. Do not implement the entire project in one response. Work one milestone at a time.
2. Before coding, explain the requirement, design, data flow and alternatives.
3. Prefer Python standard-library solutions when they teach the concept clearly.
4. For every new Python concept, explain what it is, why it is used, a tiny example, and where it appears in this repository.
5. Use type hints, readable names, small functions, focused modules and useful docstrings.
6. Add or update pytest tests for every behaviour change. Never claim tests pass unless you ran them.
7. Explain every dependency: what problem it solves, why selected, and alternatives.
8. Do not hide core logic behind a framework before I understand the underlying concept.
9. Never hardcode secrets. Validate external input. Handle errors explicitly.
10. After each milestone, provide: files changed, execution flow, Python concepts learned, tests run, risks, and 5 oral-review questions.
11. Ask me to explain the change before moving to the next milestone.
12. If uncertain about a library API, inspect the installed version and its official docs; do not guess.

## Project rules
- Money: never float. Parse with Decimal, store integer paise (₹125.50 -> 12550).
- Layers: cli.py (argparse/print only) -> service.py -> repository.py (all SQL). reports.py stays pure (no I/O).
- Explanations to me in Tanglish (Tamil + English) are fine.
- Commands: `uv run pytest`, `uv run ruff check .`, `uv run ruff format .`, `uv run mypy`, `uv run expense-tracker`

## Milestone status
All of M1–M6 are implemented (built in one go on the user's request, 2026-12-05).
Next: the user studies docs/PROJECT1_GUIDE.md and passes the completion gate (section 1.8).
Web UI added (2026-12-05): `expense-tracker ui` -> web/server.py (stdlib http.server) + web/static (vanilla JS, no CDN). It must keep reusing ExpenseService; no business logic in the web layer.
Added 2026-12-05: separate income/expense categories (schema v2 triggers), monthly report card
(this month vs last month + 12-month trend for a category or note keyword; CLI `trend`), and
GPay statement PDF import (gpay.py, schema v3 `category_rules`, CLI `import-gpay`/`rules`, UI drawer).
pypdf is the only runtime dependency. Parser not yet checked against a real GPay PDF from the user.
docs/PROJECT1_GUIDE.md and the PDF guide do not cover the trend report or GPay import yet.
Optional extensions (roadmap 1.9): recurring transactions, bank CSV adapters, report Strategy pattern.
