# AI Automation System

Project 5 of my [*Python for AI Engineering*](../README.md) roadmap: an AI agent that
works on my finances through the [Project 3 Expense API](../project-3-expense-api/), and a
weekly research digest built from [Project 2](../project-2-web-scraper/) and
[Project 4](../project-4-doc-assistant/), both reaching me on Telegram.

```
Telegram ─▶ LangGraph agent (Gemini) ─▶ tools ─▶ Expense API (Project 3)
               │ write tool?                         ▲
               └─▶ ✋ pause: "Add expense ₹250 · food?" [Approve] [Reject] ─┘

weekly: new arXiv papers (P2) ─▶ ingest (P4) ─▶ summaries + budget status ─▶ Telegram
```

## Status
- **M1 Tools ✅**: typed Expense API client (login, token reuse, one re-login on 401,
  problem+json errors) and 9 tools: 4 read, 5 write, each write with a plain-sentence
  preview for approval
- M2 agent graph (LangGraph + Gemini) · M3 approvals + memory · M4 Telegram ·
  M5 research digest · M6 quality + ship

## Run (M1: the tools by hand)
Needs [uv](https://docs.astral.sh/uv/) and the Expense API running (Project 3:
`docker compose up -d --build api`, or `EXPENSE_API_STORAGE=memory` for a throwaway one).
```
uv sync
cp .env.example .env        # EXPENSE_API_URL, and an account for the agent
uv run automation tools     # what the agent may do: read tools and WRITE tools
uv run automation call month_summary '{"month": "2026-12"}'
uv run automation call find_transactions '{"category": "food", "sort": "largest", "limit": 5}'
uv run automation call add_transaction '{"kind": "expense", "amount": 250, "category": "food", "note": "lunch"}'
#  -> Add expense ₹250.00 · food · today (2026-12-10) · lunch
#     Do it? [y/N]
```

## Tools
| tool | kind | what |
|---|---|---|
| `list_categories` | read | valid categories for expenses and income |
| `find_transactions` | read | filter by month, kind, category, note text; sort; limit |
| `month_summary` | read | income, expense, balance, per category, budgets |
| `budget_status` | read | each budget: spent, remaining, % used, exceeded |
| `add_transaction` | WRITE | new income / expense |
| `update_transaction` | WRITE | change only the given fields |
| `delete_transaction` | WRITE | delete one (the preview shows the real record) |
| `set_budget` / `remove_budget` | WRITE | monthly budget per expense category |

How a call is handled:
1. Unknown tool or invalid arguments (Pydantic): a message naming each bad field.
2. The API refuses (wrong category for the kind, not found): a message with its reason.
3. Server down, or the agent's login refused: raised. The model cannot fix those, a
   person has to.

The model gets messages instead of exceptions, so it can correct itself: told
"'salary' is not an expense category. Expense categories: food, transport, ...", it can
call again correctly. Amounts that come as JSON floats (`250.1`) go through `str()`
before `Decimal`, so they stay exact.

## Design
```
config.py          Settings (.env): Expense API URL and the agent's account (SecretStr)
expense_client.py  ExpenseClient: login + token reuse, typed responses, ApiProblem /
                   ApiLoginFailed / ApiUnavailable
tools.py           Args models (the model's manual), TOOLS registry, call_tool, preview
cli.py             automation tools | call
```

## Quality checks
```
uv run pytest      # 34 tests, against the REAL Project 3 app in memory (no Docker)
uv run ruff check . && uv run mypy
```
The tests are contract tests: Project 3 is a dev dependency, and each test starts its
app with memory storage, so an API change on either side breaks a test, not the agent.
