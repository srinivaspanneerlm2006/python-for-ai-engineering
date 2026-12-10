"""Command line for the agent and its tools.

    automation ask "How much did I spend on food this month?"     one question (M2)
    automation chat                                               a conversation (M2)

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
import sys
from collections.abc import Callable

from langchain_core.messages import AnyMessage, HumanMessage, ToolMessage

from automation.agent import ChatModel, answer_text, build_agent
from automation.config import Settings
from automation.expense_client import ApiError, ExpenseClient, make_http
from automation.model import build_model
from automation.tools import TOOLS, ToolArgsError, call_tool, preview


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
    commands.add_parser("chat", help="talk to the agent (empty line or Ctrl+D ends)")
    return parser


def main(argv: list[str] | None = None, ask: Callable[[str], str] = input) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tools":
        return show_tools()
    try:
        if args.command in ("ask", "chat"):
            return talk(args, Settings(), ask, build_model)
        return run_call(args, Settings(), ask)
    except (ApiError, ToolArgsError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def talk(
    args: argparse.Namespace, settings: Settings, ask: Callable[[str], str],
    make_model: Callable[[Settings], ChatModel],
) -> int:  # fmt: skip
    model = make_model(settings)  # first: a missing key fails before any login

    def approve(tool: str, sentence: str) -> bool:
        print(f"\n  ✋ {sentence}")
        return ask("  Approve? [y/N] ").strip().lower() in ("y", "yes")

    agent = build_agent(model, client(settings), approve, settings.agent_max_steps)
    history: list[AnyMessage] = []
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
        state = agent.invoke({"messages": [*history, HumanMessage(question)], "steps": 0})
        history = state["messages"]
        for message in state["messages"][-12:]:
            if isinstance(message, ToolMessage) and message.status == "error":
                print(f"  (tool {message.name}: {message.text[:160]})")
        print(f"\nagent> {answer_text(state)}")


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
