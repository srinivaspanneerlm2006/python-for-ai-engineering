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
- **M2 Agent ✅**: a hand-written LangGraph `StateGraph` (model → tools → model loop, step
  limit), Gemini function calling, `ask` and `chat`; every write shows its preview and
  waits for "y" (in M3 the wait becomes a LangGraph interrupt)
- M3 approvals + memory · M4 Telegram · M5 research digest · M6 quality + ship

> Gemini has not been called live yet (no key): the agent is tested with a scripted model
> against the real Project 3 app. The first real run is `automation chat` with
> `GEMINI_API_KEY` set.

## Run
Needs [uv](https://docs.astral.sh/uv/) and the Expense API running (Project 3:
`docker compose up -d --build api`, or `EXPENSE_API_STORAGE=memory` for a throwaway one).
```
uv sync
cp .env.example .env        # EXPENSE_API_URL, and an account for the agent
uv run automation chat      # talk to the agent (needs GEMINI_API_KEY)
uv run automation ask "How much did I spend on food this month?"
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

## The agent graph
Drawn by LangGraph from the compiled graph (`get_graph().draw_mermaid()`):
```mermaid
graph TD;
	__start__([start]) --> model;
	model -.-> __end__([end]);
	model -.-> give_up;
	model -.-> tools;
	tools --> model;
	give_up --> __end__;
```
- **State**: `messages` (with the `add_messages` reducer: a node returns only its new
  messages, LangGraph appends them) and `steps` (model calls so far).
- **model**: system prompt (today's date, ₹, the rules) + the conversation + the 9 tool
  declarations go to Gemini. The reply is text, tool calls, or both.
- **route** (the dotted edges): no tool calls → end; tool calls and steps < 8 → tools;
  tool calls but no steps left → give_up.
- **tools**: runs every call of the reply (Gemini may ask for several at once) and answers
  each with a `ToolMessage` carrying the call's id. Writes run only after approval.
- **give_up**: answers the open calls with "not run" (the model refuses histories with
  unanswered calls) and tells the person it stopped.

Example run (`ask "How much on food this month?"`):
```
model  -> tool_calls: month_summary(month="2026-12")
tools  -> {"expense_by_category": {"food": "250.00"}, ...}
model  -> "You spent ₹250.00 on food in December."     (no tool calls: end, 2 steps)
```
Why LangChain's `ChatGoogleGenerativeAI` and not google-genai directly (as in Project 4):
LangGraph passes LangChain messages around, and this class converts tool calls and results
to Gemini's format and back, including the "thought signatures" Gemini requires on
function calls when the history is sent again.

## Design
```
config.py          Settings (.env): Expense API URL and the agent's account (SecretStr)
expense_client.py  ExpenseClient: login + token reuse, typed responses, ApiProblem /
                   ApiLoginFailed / ApiUnavailable
tools.py           Args models (the model's manual), TOOLS registry, call_tool, preview,
                   spec() = the declaration the model sees
agent.py           AgentState, system prompt, build_agent: the StateGraph
model.py           Gemini (ChatGoogleGenerativeAI) with the tools bound
cli.py             automation ask | chat | tools | call
```

## Quality checks
```
uv run pytest      # 51 tests, against the REAL Project 3 app in memory (no Docker)
uv run ruff check . && uv run mypy
```
The tests are contract tests: Project 3 is a dev dependency, and each test starts its
app with memory storage, so an API change on either side breaks a test, not the agent.
The agent is tested with a scripted model (`tests/scripted.py`): replies written in the
test, so every path is exact and free: plain answer, tool loop, parallel calls,
self-correction after an error, approved / rejected / disabled writes, step limit,
server down. The Gemini declarations are checked offline by converting the specs.
