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
  limit), Gemini function calling, `ask` and `chat`
- **M3 Approvals + memory ✅**: before any write the graph stops (`interrupt()`) with the
  preview; conversations and waiting approvals are saved in PostgreSQL (LangGraph's
  checkpointer), per thread, so an approval can come later, even after a restart
- **M4 Telegram ✅**: `automation bot`, the agent in a private Telegram chat; every change
  comes as a message with ✅ Approve / ❌ Reject buttons; only listed user ids
- M5 research digest · M6 quality + ship

> Gemini and Telegram have not been called live yet (no key, no bot token): the agent is
> tested with a scripted model against the real Project 3 app, the bot against a fake
> Telegram. The first real runs are `automation chat`, then `automation bot`.

## Run
Needs [uv](https://docs.astral.sh/uv/) and the Expense API running (Project 3:
`docker compose up -d --build api`, or `EXPENSE_API_STORAGE=memory` for a throwaway one).
```
uv sync
cp .env.example .env        # EXPENSE_API_URL, an account for the agent, POSTGRES_PASSWORD
docker compose up -d        # PostgreSQL for conversations (127.0.0.1:5436)
uv run automation chat      # talk to the agent (needs GEMINI_API_KEY)
uv run automation chat --thread groceries   # another conversation; same name = continue it
uv run automation ask "How much did I spend on food this month?"
uv run automation bot       # the Telegram bot (see "Telegram" below)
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
	model -.-> approval;
	model -.-> give_up;
	model -.-> tools;
	approval --> tools;
	tools --> model;
	give_up --> __end__;
```
- **State**: `messages` (with the `add_messages` reducer: a node returns only its new
  messages, LangGraph appends them), `steps` (model calls so far) and `decisions`
  (call id → the person's yes / no).
- **model**: system prompt (today's date, ₹, the rules) + the conversation + the 9 tool
  declarations go to Gemini. The reply is text, tool calls, or both.
- **route** (the dotted edges): no tool calls → end; no steps left → give_up; a write
  among the calls → approval; only reads → tools.
- **approval**: for each write, `interrupt({tool, preview, call_id})`. The graph stops
  there and the checkpointer saves it; `Command(resume=True/False)` continues it, from
  this process or another one. This node has **no side effects**: see below.
- **tools**: runs every call of the reply (Gemini may ask for several at once) and answers
  each with a `ToolMessage` carrying the call's id. A write runs only with an explicit
  yes in `decisions`; a no becomes "the person rejected this action".
- **give_up**: answers the open calls with "not run" (the model refuses histories with
  unanswered calls) and tells the person it stopped.

Example run (`ask "How much on food this month?"`):
```
model  -> tool_calls: month_summary(month="2026-12")
tools  -> {"expense_by_category": {"food": "250.00"}, ...}
model  -> "You spent ₹250.00 on food in December."     (no tool calls: end, 2 steps)
```
### Why approval and tools are two nodes
On resume LangGraph runs the interrupted node again **from its start** (an `interrupt()`
already answered returns the saved answer). One node that "writes #1, then asks about
#2" would write #1 twice; `tests/test_approvals.py` shows exactly that in a three-line
graph. So the approval node only asks (and can run any number of times), and the tools
node runs once, after every answer is in.

### Memory: threads and the checkpointer
After every step the checkpointer (`langgraph-checkpoint-postgres`) saves the thread's
whole state. A thread is one conversation (`--thread NAME`; in M4, one per Telegram
chat). Same thread later = the model sees the earlier turns; a pending approval is
still pending, and `chat` asks about it first. Only the last 40 messages go to the
model, cut at a question so no tool result loses its call.

## Telegram
1. In Telegram, talk to @BotFather: `/newbot`, pick a name; it gives a token.
   Put it in `.env` as `TELEGRAM_BOT_TOKEN` (never in chat or in git).
2. `uv run automation bot` with `TELEGRAM_ALLOWED_USER_IDS` still empty refuses to start;
   put any number there first, start the bot, message it: it answers "Your Telegram user
   id is N". Put N in `.env` (several: `111,222`) and restart.
3. Ask away. A change arrives as:
```
Shall I do this?

Add expense ₹250.00 · food · today (2026-12-10) · lunch
[ ✅ Approve ]  [ ❌ Reject ]
```
How it works (`bot.py`, `telegram.py`):
- **Long polling**: `getUpdates` waits up to 30 s for news; no public URL or webhook is
  needed, so the bot runs on a laptop. Updates are handled one at a time.
- **Telegram client**: five Bot API methods over httpx (no bot framework: those are
  async, the agent is not, and five methods are easy to own and to fake in tests).
- **Who**: only listed user ids, only private chats (in a group anyone could press the
  buttons). A stranger only learns their own id; the model never sees their message.
- **Thread** per person: `telegram-<user id>` in Postgres, so a restart keeps the chat
  and the waiting approval; the button still works afterwards.
- **Buttons** carry the call id (`y:<id>` / `n:<id>`). A press counts only if exactly that
  call is waiting: an old button, a double tap or forged data approves nothing. After a
  press the buttons are replaced by "✅ Approved" / "❌ Rejected".
- A new message while an approval waits gets the question and buttons again.
- Failures (API down, model error) become a short message; the bot keeps running.
  Telegram errors back off 1, 2, 4 … 60 s.
- The token is in every request URL: httpx's request log is switched off and our errors
  never include the URL.
- Messages are sent as plain text (no Markdown), so notes with `*` or `_` cannot break
  or style a message. Longer than 4096 characters: cut.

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
                   Conversation: ask / decide / pending for one thread
model.py           Gemini (ChatGoogleGenerativeAI) with the tools bound
memory.py          PostgreSQL checkpointer (creates LangGraph's tables itself)
telegram.py        Bot API client (getUpdates, sendMessage, buttons, edits)
bot.py             Bot: who may talk, one thread per person, buttons -> decide(), run loop
cli.py             automation ask | chat | bot | tools | call
```

## Quality checks
```
uv run pytest      # 80 tests, against the REAL Project 3 app in memory; the restart
                   # test uses the compose Postgres (skipped when it is not running)
uv run ruff check . && uv run mypy
```
The tests are contract tests: Project 3 is a dev dependency, and each test starts its
app with memory storage, so an API change on either side breaks a test, not the agent.
The agent is tested with a scripted model (`tests/scripted.py`): replies written in the
test, so every path is exact and free: plain answer, tool loop, parallel calls,
self-correction after an error, approved / rejected / disabled writes, step limit,
server down. The Gemini declarations are checked offline by converting the specs.
Approvals: pause and resume, no = nothing written, two writes in one reply each written
once, threads kept apart, and a waiting approval found by a NEW connection and graph.
The bot runs against a fake Telegram (`tests/fake_telegram.py`, an httpx MockTransport):
buttons, stale and double presses, strangers, groups, failures, back-off, restarts.
