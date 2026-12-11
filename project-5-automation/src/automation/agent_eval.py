"""The agent eval set: real questions, scored in code, never by another model.

Each case (eval/agent_cases.jsonl) gets a FRESH Expense API: the real Project 3 app in
memory (never your data), filled with the case's seed. The agent answers; every approval
it asks for is answered with the case's `approve`. Then plain code checks:

    tools          each of these tools was called          (did it look things up?)
    tools_any      at least one of these was called
    not_tools      none of these was called                (no delete when unsure)
    approvals      exactly this many approvals were asked  (writes always ask)
    transactions   this many transactions exist afterwards (did the write happen once?)
    budgets        {category: limit} exist afterwards
    contains       the answer contains each text (case-insensitive; "1,250" or "1250")
    max_calls      at most this many model calls           (no wandering)

Dates in seeds and texts: {this_month}, {last_month} (YYYY-MM) and {today}.

With Gemini this costs money (a few calls per case), so `automation eval-agent` needs
--yes. The cases are the agent's regression tests: change the prompt or the model, run
them, compare the pass rate.
"""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, cast

import httpx
from langchain_core.exceptions import ModelRateLimitError
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from automation.agent import ChatModel, Conversation, build_agent
from automation.expense_client import ExpenseClient
from automation.tools import TOOLS, call_tool

CASES_FILE = Path(__file__).resolve().parents[2] / "eval" / "agent_cases.jsonl"
SANDBOX_USER = ("eval@example.com", "eval sandbox passphrase")


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str] = []
    tools_any: list[str] = []
    not_tools: list[str] = []
    approvals: int | None = None
    transactions: int | None = None
    budgets: dict[str, str] = {}
    contains: list[str] = []
    max_calls: int | None = None


class Seed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transactions: list[dict[str, Any]] = []
    budgets: list[dict[str, Any]] = []


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    question: str
    approve: bool = True
    seed: Seed = Seed()
    expect: Expect = Field(default_factory=Expect)


def load_cases(path: Path = CASES_FILE) -> list[Case]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Case.model_validate_json(line) for line in lines if line.strip()]


def fill(text: str, today: date) -> str:
    last = (today.replace(day=1) - date.resolution).strftime("%Y-%m")
    return (text.replace("{this_month}", f"{today:%Y-%m}").replace("{last_month}", last)
            .replace("{today}", today.isoformat()))  # fmt: skip


def filled(value: Any, today: date) -> Any:
    if isinstance(value, str):
        return fill(value, today)
    if isinstance(value, dict):
        return {k: filled(v, today) for k, v in value.items()}
    if isinstance(value, list):
        return [filled(v, today) for v in value]
    return value


@contextmanager
def sandbox() -> Iterator[ExpenseClient]:
    """A fresh Project 3 Expense API in memory. Project 3 is a DEV dependency: the eval is
    a development tool and does not exist in the production image."""
    try:
        from expense_api.config import Settings as ApiSettings
        from expense_api.main import create_app
        from expense_api.repository import memory_storage
        from fastapi.testclient import TestClient
    except ImportError as error:  # pragma: no cover - only outside the dev environment
        raise RuntimeError("the eval needs Project 3 (a dev dependency): run `uv sync`") from error
    settings = ApiSettings(_env_file=None, expense_api_storage="memory",
                           jwt_secret="eval-only-" + "x" * 40)  # fmt: skip
    email, password = SANDBOX_USER
    with TestClient(create_app(memory_storage(), settings), base_url="http://eval.test") as http:
        http.post("/auth/register", json={"email": email, "password": password})
        # TestClient IS an httpx.Client (the same contract-test trick as tests/conftest.py)
        yield ExpenseClient(cast(httpx.Client, http), email, SecretStr(password))


@dataclass
class Result:
    case: Case
    failures: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    approvals: int = 0
    model_calls: int = 0
    answer: str = ""
    error: str | None = None

    @property
    def passed(self) -> bool:
        return not self.failures and self.error is None


def run_case(case: Case, model: ChatModel, today: date, max_steps: int = 8) -> Result:
    result = Result(case)
    with sandbox() as api:
        for item in filled(case.seed.transactions, today):
            if not call_tool(api, "add_transaction", item).ok:
                raise ValueError(f"{case.id}: bad seed transaction {item}")
        for item in filled(case.seed.budgets, today):
            if not call_tool(api, "set_budget", item).ok:
                raise ValueError(f"{case.id}: bad seed budget {item}")
        agent = build_agent(model, api, InMemorySaver(), max_steps, today=lambda: today)
        chat = Conversation(agent, case.id)
        try:
            turn = chat.ask(fill(case.question, today))
            while turn.pending is not None:
                result.approvals += 1
                turn = chat.decide(case.approve)
            result.answer = turn.answer
        except ModelRateLimitError:
            raise  # the quota ran out: not the agent's fault, the run stops (see cli.eval_agent)
        except Exception as error:  # a crash is a failed case, not a failed eval run
            result.error = f"{type(error).__name__}: {error}"
        replies = [m for m in chat.messages() if isinstance(m, AIMessage)]
        result.model_calls = int(agent.get_state(chat.config).values.get("steps", 0))
        result.tools = [c["name"] for m in replies for c in m.tool_calls]
        result.failures = check(case.expect, result, api, today)
    return result


def check(expect: Expect, result: Result, api: ExpenseClient, today: date) -> list[str]:
    problems = []
    used = set(result.tools)
    problems += [f"did not call {t}" for t in expect.tools if t not in used]
    if expect.tools_any and not used & set(expect.tools_any):
        problems.append(f"called none of {', '.join(expect.tools_any)}")
    problems += [f"called {t}" for t in expect.not_tools if t in used]
    if expect.approvals is not None and result.approvals != expect.approvals:
        problems.append(f"asked {result.approvals} approval(s), expected {expect.approvals}")
    if expect.transactions is not None:
        total = call_tool(api, "find_transactions", {"limit": 50}).content["total"]
        if total != expect.transactions:
            problems.append(f"{total} transactions afterwards, expected {expect.transactions}")
    if expect.budgets:
        month = f"{today:%Y-%m}"
        have = {
            b["category"]: b["limit"]
            for b in call_tool(api, "budget_status", {"month": month}).content
        }
        for category, limit in expect.budgets.items():
            if have.get(category) != limit:
                problems.append(f"budget {category} is {have.get(category)}, expected {limit}")
    answer = result.answer.lower()
    for text in expect.contains:
        options = [fill(o, today).lower() for o in text.split("|")]
        if not any(o in answer for o in options):
            problems.append(f"answer lacks {text!r}")
    if expect.max_calls is not None and result.model_calls > expect.max_calls:
        problems.append(f"{result.model_calls} model calls, at most {expect.max_calls}")
    return problems


def run_all(cases: Sequence[Case], make_model: Callable[[Case], ChatModel], today: date,
            on_result: Callable[[Result], None] | None = None) -> list[Result]:  # fmt: skip
    results = []
    for case in cases:
        result = run_case(case, make_model(case), today)
        results.append(result)
        if on_result is not None:
            on_result(result)
    return results


def show(result: Result) -> str:
    mark = "PASS" if result.passed else "FAIL"
    line = f"{mark} {result.case.id:<28} tools: {', '.join(result.tools) or '-'}"
    details = [f"       - {p}" for p in result.failures]
    if result.error:
        details.append(f"       - crashed: {result.error}")
    if not result.passed:
        details.append(f"       answer: {result.answer[:200]!r}")
    return "\n".join([line, *details])


def summary(results: Sequence[Result]) -> str:
    passed = sum(r.passed for r in results)
    return f"{passed}/{len(results)} cases passed ({passed / max(len(results), 1):.0%})"


def validate_names(cases: Sequence[Case]) -> list[str]:
    """Typos in tool names would make a check silently meaningless."""
    problems = []
    for case in cases:
        for name in [*case.expect.tools, *case.expect.tools_any, *case.expect.not_tools]:
            if name not in TOOLS:
                problems.append(f"{case.id}: unknown tool {name!r}")
    ids = [c.id for c in cases]
    problems += [f"duplicate id {i!r}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    return problems


def row(result: Result) -> dict[str, Any]:
    return {"id": result.case.id, "passed": result.passed, "failures": result.failures,
            "tools": result.tools, "approvals": result.approvals, "error": result.error,
            "answer": result.answer}  # fmt: skip


def append(result: Result, path: Path) -> None:
    """One JSON line per finished case, written at once: a run stopped by the quota keeps
    everything finished so far."""
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row(result), ensure_ascii=False) + "\n")


def saved(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def saved_summary(rows: Sequence[dict[str, Any]], total: int) -> str:
    passed = sum(bool(r["passed"]) for r in rows)
    head = f"{passed}/{len(rows)} cases passed ({passed / max(len(rows), 1):.0%})"
    return head if len(rows) >= total else f"{head}; {total - len(rows)} of {total} not run yet"
