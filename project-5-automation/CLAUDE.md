# AI Automation System — Project 5 of the Python for AI Engineering roadmap

You are my Python engineering mentor and implementation assistant.
1. Work ONE milestone at a time. Do not start the next milestone until I ask.
2. Before coding, explain the requirement, design, data flow and alternatives.
3. For every new concept: what it is, why it is used, a tiny example, where it appears here.
4. Type hints, small functions, focused modules, useful docstrings.
5. Add/update pytest tests for every behaviour change. Never claim tests pass unless you ran them.
6. Explain every dependency: what problem it solves, why it was chosen, alternatives.
7. After each milestone: files changed, execution flow, concepts learned, tests run, risks, 5 oral-review questions.
8. Explanations in Tanglish (Tamil + English).

## Decisions (user, 2026-12-10)
- Use case: finance agent over the Project 3 Expense API + weekly research digest (P2 scrape -> P4 ingest -> summaries + budget status).
- LLM: Google Gemini (same key as Project 4; the user adds it later). Tests use scripted/fake models; never a paid API in tests.
- Agent framework: LangGraph, low-level StateGraph (own model node, tool node, routing); NOT the prebuilt create_react_agent, so the loop stays visible.
- Channel: Telegram bot with approval buttons (token from @BotFather later; fake until then).

## Project rules
- WRITE tools change real data: from M3 the graph must pause (interrupt) and get a person's approval, showing tools.preview(). Never run a write without it.
- LangGraph re-runs an interrupted node from its START on resume: keep side effects AFTER the approval, never before (test it).
- The `approval` node only calls interrupt(); it must never write or call anything with side effects. A write runs in `tools` only when decisions[call_id] is True.
- Postgres for this project: port 5436 (5433/5434/5435 belong to other projects: never touch them). Never `docker compose down -v`.
- Tool errors the model can fix -> messages (ToolResult ok=False). Server down / login refused -> raised.
- Gemini ran live on 2026-12-11 (free tier: gemini-3.8-flash 5 requests/min, 20/day; `GEMINI_REQUESTS_PER_MINUTE=5` in .env). The user chose to stay on the free tier: run `eval-agent --yes --save eval/results.jsonl` once a day until all cases are done (a 429 stops the run, the next run continues). Telegram not run live yet (no token): first run = `automation bot`.
- Bot: only TELEGRAM_ALLOWED_USER_IDS, only private chats; a button press counts only if its call id is the one waiting. Never log request URLs (the bot token is in them).
- Digest: Projects 2 and 4 only through their own commands (subprocess, argument list, never shell=True); Project 2's SQLite only read-only. "New papers" = since the last SENT digest. Do not install the systemd timer for the user: they run deploy/install-timer.sh.
- `eval-agent` with Gemini costs money: it refuses without --yes; keep that guard. It runs on a sandbox Expense API, never the real one. Record the first real pass rate in the README.
- Every model call goes through MeteredModel (usage.py); tests use the autouse in-memory usage sink, never the real database.
- Money is Decimal; float tool arguments go through str() first.
- Secrets only in `.env` (git-ignored); variables documented in `.env.example`.
- Do not run `uv init` here: /home/blackman/pyproject.toml is a uv workspace.
- Project 3 is a dev dependency (path, editable): tests run its real app in memory.
- Commands: `uv run pytest`, `uv run ruff check .`, `uv run ruff format .`, `uv run mypy`, `uv run automation ask|chat|bot|digest|eval-agent|usage|tools|call`, `docker compose --profile bot up -d --build`, `docker compose up -d` (Postgres on 5436)

## Milestones
- [x] M1 Tools: typed Expense API client, read/write tools with Pydantic args, previews, contract tests against Project 3
- [x] M2 Agent graph: LangGraph StateGraph, Gemini function calling, model <-> tools loop, step limit
- [x] M3 Approvals + memory: interrupt before writes, Postgres checkpointer, threads, resume
- [x] M4 Telegram: bot, approve/reject buttons, allowed users only
- [x] M5 Research digest: P2 scrape -> P4 ingest -> summaries + budget status -> Telegram, weekly schedule
- [x] M6 Quality + ship: agent eval set, cost logging, CI, Docker, README
