"""Command line: try the agent's tools by hand (M1). The agent itself arrives in M2.

    automation tools                       list the tools (read / WRITE) and their arguments
    automation call find_transactions '{"month": "2026-12", "sort": "largest"}'
    automation call add_transaction '{"kind": "expense", "amount": 250, "category": "food"}'
                                           a write: shows the preview, asks, then runs
                                           (--yes skips the question)
Needs the Expense API (Project 3) running and EXPENSE_API_EMAIL / EXPENSE_API_PASSWORD.
"""

import argparse
import json
import sys
from collections.abc import Callable

from automation.config import Settings
from automation.expense_client import ApiError, ExpenseClient, make_http
from automation.tools import TOOLS, ToolArgsError, call_tool, preview


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="automation", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tools", help="list the tools")
    call = commands.add_parser("call", help="run one tool")
    call.add_argument("tool", choices=sorted(TOOLS))
    call.add_argument("args", nargs="?", default="{}", help="arguments as a JSON object")
    call.add_argument("--yes", action="store_true", help="run a write tool without asking")
    return parser


def main(argv: list[str] | None = None, ask: Callable[[str], str] = input) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tools":
        return show_tools()
    try:
        return run_call(args, Settings(), ask)
    except (ApiError, ToolArgsError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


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
