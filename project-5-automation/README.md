# AI Automation System

[![AI Automation System](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/automation.yml/badge.svg)](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/automation.yml)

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

## Status: v1.0.0 (all 6 milestones)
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
- **M5 Research digest ✅**: every Monday, Project 2 scrapes arXiv, Project 4 ingests,
  new papers get a one-line summary, this month's budgets are added, and it all goes to
  Telegram (`automation digest`, systemd timer in `deploy/`)
- **M6 Quality + ship ✅**: an agent eval set scored in code (12 cases), token / cost
  logging for every model call, GitHub Actions CI, Docker image for the bot

> **First live run, 2026-12-11** (Gemini free tier, real Project 3 API):
> - `ask` answered from the real data; an add with "y" saved ₹50, an add with "n" saved
>   nothing and the agent said it was declined.
> - `digest --dry-run`: Project 2 scraped 40 new papers, Project 4 embedded 75 chunks
>   with Gemini, 8 papers listed, budgets from the API; summaries fell back to first
>   sentences because the quota was used up (the step reported it, the digest went on).
> - Free tier limits for `gemini-3.8-flash`: **5 requests per minute, 20 per day**. Set
>   `GEMINI_REQUESTS_PER_MINUTE=5` (calls wait their turn); 20 a day is too few for the
>   eval (~40 calls). On the free tier run `automation eval-agent --yes --save
>   eval/results.jsonl` once a day: a 429 stops the run (it is not counted as a failed
>   case), finished cases stay in the file, the next run does only the rest.
> - **Agent eval, `gemini-3.5-flash-lite`: 12/12 cases passed (100%)**, 29 model calls, answers in `eval/results-lite.jsonl`
>   (2026-12-11). Lite answers in about 1-8 s a call; `gemini-3.8-flash` took 3-15 s and
>   often returned 503 "high demand" on the free tier, so `.env` now uses lite. The flash
>   eval is still to run (its own daily quota). 12 short, clear cases: a smoke test of tool
>   choice and approvals, not proof of quality on messy questions.
> - `bot` ran live with Telegram: questions answered, the approve button saved a write.
>   A slow model makes buttons expire (Telegram wants an answer within seconds, the bot
>   handles one update at a time); a 503 now gets a clear "try again" reply.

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
uv run automation digest --dry-run --no-scrape --no-ingest   # see a digest, send nothing
uv run automation usage     # model calls, tokens (and cost, with prices in .env)
uv run automation eval-agent --yes   # the eval set against Gemini (costs money)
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

## Weekly research digest
```
1 scrape     Project 2  uv run web-scraper scrape arxiv --topic T   (each DIGEST_TOPICS)
2 ingest     Project 4  uv run doc-assistant ingest                 (reads Project 2's DB)
3 papers     new since the last SENT digest, from Project 2's SQLite (read-only)
4 summaries  one line per paper: Gemini structured output; no key -> first sentence
5 budgets    this month from the Expense API (code, not the model: exact numbers)
6 send       Telegram, to every allowed user; then recorded in digest_runs (Postgres)
```
Example. The papers are from a real dry run on the Project 2 database (no key, so first
sentences); the budget and failed-step lines are illustrative (no Expense API account yet):
```
📚 Weekly digest · 10 Dec 2026
New papers since 03 Dec: 8

1. WüNLP at COILD-INDIC-MT 2026: LoRA-Tuned LLMs for Direct Indic-Indic Translation ...
   We present our submission to the COILD-INDIC-MT 2026 shared task, which focuses on ...
   https://arxiv.org/abs/2612.13565v1
...
💰 Budgets
2026-12: spent ₹1,250.50, income ₹0.00, balance -₹1,250.50
• food: ₹1,250.50 of ₹1,000.00 (125%) ⚠️ over

⚠️ Steps that failed:
• ingest: GEMINI_API_KEY is not set
```
- **Steps are independent**: a failed scrape still sends the papers we have; a down
  Expense API still sends the papers; the digest lists what failed.
- **Projects 2 and 4 run as their own commands** (subprocess, an argument list, never a
  shell string): each keeps its own dependencies, `.env` and database.
- **At least once**: "new" means since the last digest that was SENT. If sending fails,
  next week's digest includes those papers again.
- **Abstracts are data**: the summary prompt says so, and only ids we asked about are
  used, so a paper cannot add other papers or links.
- Long digests are split at paper boundaries (Telegram: 4096 characters a message).

Schedule: a systemd **user** timer, every Monday 08:00 (`Persistent=true`: if the laptop
was off, it runs at the next start; systemd never runs two at once).
```
bash deploy/install-timer.sh                         # install + start the timer
systemctl --user start automation-digest.service     # run once now
journalctl --user -u automation-digest               # its output
systemctl --user disable --now automation-digest.timer
```
For a full digest the Expense API, Project 4's database (5435) and the keys must be
there; anything missing shows up as a failed step, not as a crash.

Why LangChain's `ChatGoogleGenerativeAI` and not google-genai directly (as in Project 4):
LangGraph passes LangChain messages around, and this class converts tool calls and results
to Gemini's format and back, including the "thought signatures" Gemini requires on
function calls when the history is sent again.

## Agent eval set
`eval/agent_cases.jsonl`: 12 real requests, each run against a FRESH in-memory Expense API
(Project 3's real app, never your data) seeded for the case. Scored in plain code, not by
another model:

| check | example |
|---|---|
| tools called / any of / never called | `delete_transaction` never called when two coffees match |
| approvals asked | exactly 1 for an add, 0 for a question |
| state afterwards | 1 transaction left; food budget is 5000.00 |
| answer contains | "1,250.50" (alternatives with `\|`) |
| model calls | at most 3 for a simple question |

Cases: totals this / last month, add (approved, rejected), income, delete the one match,
**ask when two match**, change an amount, set a budget, over-budget question, a **prompt
injection in a note**, an off-topic request. `automation eval-agent --yes [--only ID]
[--save results.jsonl]`; without `--yes` it only says what it would cost. Pass rate:
*not measured yet (no key)*.

## Cost logging
Every model call (chat, bot, digest, eval) goes through `MeteredModel`, the same `invoke`
as the model, which records the reply's `usage_metadata` in `llm_usage` (Postgres):
time, purpose, model, input / output tokens. Never the text. Best effort: a failed write
logs a warning, the answer still goes out.
```
$ uv run automation usage --days 7          (illustrative numbers)
day         purpose  model                  calls        in      out  cost
2026-12-14  chat     gemini-3.8-flash           6    14,200      900  $0.0065
2026-12-14  digest   gemini-3.8-flash           1     9,100      640  $0.0043
total: 7 calls, 23,300 input + 1,540 output tokens, $0.0108
```
Prices are not built in (they change): set `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M`
from the Gemini pricing page, or the report shows tokens only.

## Docker
```
docker compose --profile bot up -d --build   # database + the Telegram bot
docker compose logs -f bot
```
- Two-stage image (~390 MB): uv installs the locked runtime dependencies, the runtime
  stage has only Python and the virtual environment. Runs as uid 10001, read-only.
- The lock file also lists Project 3 (a dev-only path dependency outside the build
  context), so the image installs from `uv export --frozen --no-dev` (exact versions with
  hashes) instead of `uv sync`; CI's `uv sync --locked` checks the lock is current.
- `network_mode: host` (Linux): the bot reaches the Expense API on 127.0.0.1:8080 and the
  database on 127.0.0.1:5436 as on the laptop. It opens no port.
- Not in the image: the digest (it runs Projects 2 and 4 from their folders: use the
  systemd timer) and the eval (needs Project 3).

## CI
`.github/workflows/automation.yml`, on changes to this project or to Project 3:
- **check**: `uv sync --locked`, ruff, format, mypy strict, every test, with a real
  PostgreSQL service and `REQUIRE_POSTGRES=1` (a missing database fails, never skips)
- **image**: builds the image; checks `tools` works, `bot` refuses without a token
  (exit 2), the user is 10001, and Project 3 is not inside

## Design
```
config.py          Settings (.env): Expense API URL and the agent's account (SecretStr)
expense_client.py  ExpenseClient: login + token reuse, typed responses, ApiProblem /
                   ApiLoginFailed / ApiUnavailable
tools.py           Args models (the model's manual), TOOLS registry, call_tool, preview,
                   spec() = the declaration the model sees
agent.py           AgentState, system prompt, build_agent: the StateGraph
                   Conversation: ask / decide / pending for one thread
model.py           Gemini (ChatGoogleGenerativeAI): chat_model, build_model (tools bound)
usage.py           MeteredModel, llm_usage table, usage report
agent_eval.py      eval cases, sandbox Expense API, checks, report
memory.py          PostgreSQL checkpointer (creates LangGraph's tables itself)
telegram.py        Bot API client (getUpdates, sendMessage, buttons, edits)
bot.py             Bot: who may talk, one thread per person, buttons -> decide(), run loop
digest.py          weekly digest: steps, papers, summaries, budgets, send, digest_runs
deploy/            systemd user timer + install script
cli.py             automation ask | chat | bot | digest | eval-agent | usage | tools | call
Dockerfile, compose.yaml, .github/workflows/automation.yml (repo root)
```

## Quality checks
```
uv run pytest      # 114 tests, against the REAL Project 3 app in memory; the Postgres
                   # tests use the compose database (skipped when it is not running,
                   # REQUIRE_POSTGRES=1 makes that a failure, as in CI)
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
The digest fakes Projects 2 and 4 at the subprocess boundary and uses a small SQLite
database shaped like Project 2's: order, read-only, failed steps, a failed send retried.
The eval runner is tested too: a scripted good agent passes, a scripted bad one fails
exactly the checks it breaks, a crash is a failed case, and it never uses the real API.

## Known limits
- Telegram not run live yet; the agent eval not run against Gemini yet (see the top).
- Gemini free tier: 20 requests a day per model; on 429 the CLI says so in one line, the
  bot answers "busy, try again in a minute", the digest falls back to first sentences.
- One update at a time in the bot: a slow model call makes the next message wait.
- No timeout on a waiting approval; no cleanup of old checkpoints, usage rows or digest
  runs; no spending cap (usage is logged, not limited).
- The Docker bot uses host networking (Linux only).
