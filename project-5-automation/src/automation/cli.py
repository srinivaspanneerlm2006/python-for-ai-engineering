"""Command line for the agent and its tools.

    automation ask "How much did I spend on food this month?"     one question
    automation chat [--thread NAME]                               a conversation
        Conversations are saved in PostgreSQL (docker compose up -d): the same --thread
        continues later, even after a restart, including an approval left waiting.

    automation bot                         the Telegram bot (TELEGRAM_BOT_TOKEN, allowed ids)
    automation eval-agent --yes            run the agent eval set with Gemini (costs money)
    automation usage [--days 30]           model calls, tokens and cost
    automation digest [--dry-run]          the weekly research digest (see deploy/ for the timer)

    automation tools                       list the tools (read / WRITE) and their arguments
    automation call find_transactions '{"month": "2026-12", "sort": "largest"}'
    automation call add_transaction '{"kind": "expense", "amount": 250, "category": "food"}'
                                           a write: shows the preview, asks, then runs
                                           (--yes skips the question)
Needs the Expense API (Project 3) running and EXPENSE_API_EMAIL / EXPENSE_API_PASSWORD;
ask / chat also need GEMINI_API_KEY. Changes always show what they will do and ask first.
"""

import argparse
import json
import logging
import sys
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg
from langchain_core.exceptions import ModelError, ModelRateLimitError
from langgraph.checkpoint.base import BaseCheckpointSaver

from automation import agent_eval
from automation.agent import Approval, ChatModel, Conversation, Turn, build_agent
from automation.bot import Bot, run
from automation.config import Settings
from automation.digest import DigestJob, FirstSentence, ModelSummarizer, RunLog, Summarizer
from automation.expense_client import ApiError, ExpenseClient, make_http
from automation.memory import checkpointer
from automation.model import build_model, chat_model
from automation.telegram import TelegramApi
from automation.telegram import make_http as make_telegram_http
from automation.tools import TOOLS, ToolArgsError, call_tool, preview
from automation.usage import MeteredModel, UsageLog, UsageSink, report, tokens


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="automation", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tools", help="list the tools")
    call = commands.add_parser("call", help="run one tool")
    call.add_argument("tool", choices=sorted(TOOLS))
    call.add_argument("args", nargs="?", default="{}", help="arguments as a JSON object")
    call.add_argument("--yes", action="store_true", help="run a write tool without asking")
    one = commands.add_parser("ask", help="ask the agent one question")
    one.add_argument("question")
    chat = commands.add_parser("chat", help="talk to the agent (empty line or Ctrl+D ends)")
    commands.add_parser("bot", help="run the Telegram bot (Ctrl+C stops)")
    ev = commands.add_parser("eval-agent", help="score the agent on eval/agent_cases.jsonl")
    ev.add_argument("--yes", action="store_true", help="really call Gemini (it costs money)")
    ev.add_argument("--only", help="run only cases whose id contains this text")
    ev.add_argument(
        "--save",
        type=Path,
        help="append each result as a JSON line here; cases already in the file are "
        "skipped, so a run stopped by the quota continues next time",
    )
    use = commands.add_parser("usage", help="model calls, tokens and cost per day")
    use.add_argument("--days", type=int, default=30)
    dig = commands.add_parser("digest", help="scrape, ingest, summarize, send the digest")
    dig.add_argument("--dry-run", action="store_true", help="print it; send and record nothing")
    dig.add_argument("--no-scrape", action="store_true", help="skip Project 2 (no network)")
    dig.add_argument("--no-ingest", action="store_true", help="skip Project 4")
    dig.add_argument(
        "--since",
        type=datetime.fromisoformat,
        help="papers first seen after this time (default: the last sent digest)",
    )
    for sub in (one, chat):
        sub.add_argument("--thread", default="cli", help="conversation name (default: cli)")
    return parser


def main(argv: list[str] | None = None, ask: Callable[[str], str] = input) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tools":
        return show_tools()
    try:
        if args.command == "eval-agent":
            return eval_agent(args, Settings())
        if args.command == "usage":
            return show_usage(args, Settings())
        if args.command == "bot":
            return run_bot(Settings())
        if args.command == "digest":
            return run_digest(args, Settings())
        if args.command in ("ask", "chat"):
            settings = Settings()
            model = metered(build_model(settings), settings, args.command)  # key first
            with checkpointer(settings) as saver:
                return talk(args, settings, ask, model, saver)
        return run_call(args, Settings(), ask)
    except ModelError as error:  # Gemini refused or failed: one clear line, no traceback
        print(f"error: {model_problem(error)}", file=sys.stderr)
        return 2
    except (ApiError, ToolArgsError, ValueError, RuntimeError, psycopg.OperationalError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def talk(
    args: argparse.Namespace, settings: Settings, ask: Callable[[str], str],
    model: ChatModel, saver: BaseCheckpointSaver[Any],
) -> int:  # fmt: skip
    agent = build_agent(model, client(settings), saver, settings.agent_max_steps)
    conversation = Conversation(agent, args.thread)
    waiting = conversation.pending()
    if waiting is not None:  # left open by an earlier run (or a crash): settle it first
        print(f"(an approval from earlier is still waiting in thread {args.thread!r})")
        show(conversation.decide(confirm(waiting, ask)), conversation, ask)
    questions = [args.question] if args.command == "ask" else None
    while True:
        if questions is not None:
            if not questions:
                return 0
            question = questions.pop()
        else:
            try:
                question = ask("\nyou> ").strip()
            except EOFError:
                question = ""
            if not question:
                return 0
        show(conversation.ask(question), conversation, ask)


def show(turn: Turn, conversation: Conversation, ask: Callable[[str], str]) -> None:
    """Print the answer; while the graph waits for an approval, ask and resume."""
    while turn.pending is not None:
        turn = conversation.decide(confirm(turn.pending, ask))
    print(f"\nagent> {turn.answer}")


def confirm(waiting: Approval, ask: Callable[[str], str]) -> bool:
    print(f"\n  ✋ {waiting.preview}")
    return ask("  Approve? [y/N] ").strip().lower() in ("y", "yes")


def run_bot(settings: Settings) -> int:
    if settings.telegram_bot_token is None:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set: put it in .env (see .env.example).")
    if not settings.telegram_allowed_user_ids:
        raise RuntimeError("TELEGRAM_ALLOWED_USER_IDS is empty: nobody could use the bot.")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    model = metered(build_model(settings), settings, "bot")
    telegram = TelegramApi(make_telegram_http(), settings.telegram_bot_token)
    with checkpointer(settings) as saver:
        agent = build_agent(model, client(settings), saver, settings.agent_max_steps)
        bot = Bot(telegram, agent, settings.telegram_allowed_user_ids)
        print(f"bot running for {len(settings.telegram_allowed_user_ids)} user(s); Ctrl+C stops")
        try:
            run(bot, settings.telegram_poll_seconds)
        except KeyboardInterrupt:
            print("stopped")
    return 0


def run_digest(args: argparse.Namespace, settings: Settings) -> int:
    """Each part is optional: without a Gemini key the summaries are first sentences,
    without an Expense API account there are no budgets; --dry-run needs no Telegram."""
    summarizer: Summarizer = FirstSentence()
    if settings.gemini_api_key is not None:
        sink = usage_sink(settings)

        def count(raw: Any) -> None:
            sink.record("digest", settings.agent_model, *tokens(raw))

        summarizer = ModelSummarizer(chat_model(settings), count)
    api = None
    if settings.expense_api_email is not None and settings.expense_api_password is not None:
        api = client(settings)
    telegram = None
    if settings.telegram_bot_token is not None:
        telegram = TelegramApi(make_telegram_http(), settings.telegram_bot_token)
    if not args.dry_run and not settings.telegram_allowed_user_ids:
        raise RuntimeError("TELEGRAM_ALLOWED_USER_IDS is empty: nobody to send the digest to.")
    job = DigestJob(
        topics=settings.digest_topics, per_topic=settings.digest_papers_per_topic,
        max_papers=settings.digest_max_papers, project2=settings.project2_dir,
        project4=settings.project4_dir, scraper_db=settings.scraper_db,
        timeout=settings.digest_step_timeout_seconds, summarizer=summarizer, api=api,
        telegram=telegram, chat_ids=sorted(settings.telegram_allowed_user_ids),
        log=None if args.dry_run else RunLog(settings.conninfo()),
    )  # fmt: skip
    digest = job.run(scrape_first=not args.no_scrape, ingest_first=not args.no_ingest,
                     dry_run=args.dry_run, since=args.since)  # fmt: skip
    print(digest.text())
    print("\nsteps:")
    for step in digest.steps:
        print(f"  {'ok  ' if step.ok else 'FAIL'} {step.name}: {step.detail}")
    sent = next((s for s in digest.steps if s.name == "send"), None)
    return 0 if args.dry_run or (sent is not None and sent.ok) else 1


def model_problem(error: ModelError) -> str:
    if isinstance(error, ModelRateLimitError):
        return ("Gemini rate limit reached (the free tier allows a few requests per minute). "
                "Wait a minute, or set GEMINI_REQUESTS_PER_MINUTE in .env so calls wait "
                "their turn.")  # fmt: skip
    first_line = str(error).splitlines()[0] if str(error) else ""
    return f"Gemini failed ({type(error).__name__}): {first_line[:200]}"


def usage_sink(settings: Settings) -> UsageSink:
    """Where token counts go: the Postgres table; if it is unreachable, only the log."""
    try:
        return UsageLog(settings.conninfo())
    except (RuntimeError, psycopg.Error) as error:
        logging.getLogger(__name__).warning("usage not recorded in the database: %s", error)
        return LogOnly()


class LogOnly:
    def record(self, purpose: str, model: str, input_tokens: int, output_tokens: int) -> None:
        logging.getLogger("automation.usage").info(
            "usage %s %s: tokens in=%s out=%s", purpose, model, input_tokens, output_tokens
        )


def metered(model: ChatModel, settings: Settings, purpose: str) -> ChatModel:
    return MeteredModel(model, usage_sink(settings), purpose, settings.agent_model)


def show_usage(args: argparse.Namespace, settings: Settings) -> int:
    totals = UsageLog(settings.conninfo()).totals(args.days)
    print(f"Model usage, last {args.days} days")
    print(report(totals, settings.price_input_per_m, settings.price_output_per_m))
    return 0


def eval_agent(args: argparse.Namespace, settings: Settings) -> int:
    cases = [c for c in agent_eval.load_cases() if not args.only or args.only in c.id]
    problems = agent_eval.validate_names(cases)
    if problems:
        raise ValueError("eval file: " + "; ".join(problems))
    if not args.yes:
        print(f"{len(cases)} cases, each a few Gemini calls ({settings.agent_model}): this "
              "costs money. Run again with --yes.")  # fmt: skip
        return 1
    done = {r["id"] for r in agent_eval.saved(args.save)} if args.save else set()
    todo = [c for c in cases if c.id not in done]
    if done:
        print(f"{len(done)} case(s) already in {args.save}: running the other {len(todo)}")

    def finished(result: agent_eval.Result) -> None:
        print(agent_eval.show(result), flush=True)
        if args.save:
            agent_eval.append(result, args.save)

    model = metered(build_model(settings), settings, "eval")
    try:
        results = agent_eval.run_all(todo, lambda case: model, date.today(), finished)
    except ModelRateLimitError:
        print("stopped: Gemini rate limit / daily quota reached. Finished cases are kept"
              + (f" in {args.save}; run the same command later to continue." if args.save
                 else "; use --save FILE next time to continue later."),
              file=sys.stderr)  # fmt: skip
        if not args.save:
            return 2
        results = []
    if not args.save:
        print(agent_eval.summary(results))
        return 0 if all(r.passed for r in results) else 1
    rows = [r for r in agent_eval.saved(args.save) if r["id"] in {c.id for c in cases}]
    print(agent_eval.saved_summary(rows, len(cases)))
    return 0 if len(rows) == len(cases) and all(r["passed"] for r in rows) else 1


def show_tools() -> int:
    for tool in TOOLS.values():
        kind = "WRITE" if tool.writes else "read "
        fields = ", ".join(tool.schema().get("properties", {}))
        print(f"{kind} {tool.name}({fields})\n      {tool.description}")
    return 0


def client(settings: Settings) -> ExpenseClient:
    if settings.expense_api_email is None or settings.expense_api_password is None:
        raise ValueError("Set EXPENSE_API_EMAIL and EXPENSE_API_PASSWORD in .env "
                         "(an account on the Expense API, see README).")  # fmt: skip
    http = make_http(settings.expense_api_url, settings.expense_api_timeout_seconds)
    return ExpenseClient(http, settings.expense_api_email, settings.expense_api_password)


def run_call(args: argparse.Namespace, settings: Settings, ask: Callable[[str], str]) -> int:
    try:
        raw = json.loads(args.args)
    except json.JSONDecodeError as error:
        raise ValueError(f"arguments are not valid JSON: {error}") from error
    if not isinstance(raw, dict):
        raise ValueError('arguments must be a JSON object, e.g. {"month": "2026-12"}')
    api = client(settings)
    if TOOLS[args.tool].writes and not args.yes:
        print(preview(api, args.tool, raw))
        if ask("Do it? [y/N] ").strip().lower() not in ("y", "yes"):
            print("cancelled: nothing changed")
            return 1
    result = call_tool(api, args.tool, raw)
    print(json.dumps(result.content, ensure_ascii=False, indent=2, default=str))
    return 0 if result.ok else 1
