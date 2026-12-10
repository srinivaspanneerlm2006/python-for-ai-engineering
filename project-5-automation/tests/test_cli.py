"""The CLI: list tools, call reads, and writes only after a yes."""

from collections.abc import Iterator
from typing import Any

import pytest

from automation import cli
from automation.expense_client import ExpenseClient
from automation.tools import call_tool


@pytest.fixture
def use_api(api: ExpenseClient, monkeypatch: pytest.MonkeyPatch) -> ExpenseClient:
    monkeypatch.setattr(cli, "client", lambda settings: api)
    return api


def run(capsys: pytest.CaptureFixture[str], *argv: str, answer: str = "") -> tuple[int, str]:
    code = cli.main(list(argv), ask=lambda prompt: answer)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_tools_lists_reads_and_writes(capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "tools")
    assert code == 0
    assert "read  find_transactions(month, kind, category, text, sort, limit)" in out
    assert "WRITE delete_transaction(id)" in out


def test_write_needs_a_yes(use_api: Any, capsys: pytest.CaptureFixture[str]) -> None:
    add = '{"kind": "expense", "amount": 40, "category": "transport", "note": "bus"}'
    code, out = run(capsys, "call", "add_transaction", add, answer="n")
    assert code == 1 and "Add expense ₹40.00 · transport" in out and "nothing changed" in out
    code, out = run(capsys, "call", "find_transactions")
    assert '"total": 0' in out
    code, out = run(capsys, "call", "add_transaction", add, answer="y")
    assert code == 0 and '"amount": "40.00"' in out
    code, out = run(capsys, "call", "add_transaction", add, "--yes")
    assert code == 0
    assert '"total": 2' in run(capsys, "call", "find_transactions")[1]


def test_refused_calls_exit_1(use_api: Any, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "call", "delete_transaction", '{"id": 42}', "--yes")
    assert code == 1 and "The Expense API refused" in out


@pytest.mark.parametrize(
    ("args", "message"),
    [("{oops", "not valid JSON"), ("[1, 2]", "must be a JSON object")],
)
def test_bad_json(
    use_api: Any, capsys: pytest.CaptureFixture[str], args: str, message: str
) -> None:
    code, out = run(capsys, "call", "month_summary", args)
    assert code == 2 and message in out


def test_missing_login_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EXPENSE_API_EMAIL", "")
    monkeypatch.delenv("EXPENSE_API_PASSWORD", raising=False)
    code, out = run(capsys, "call", "month_summary")
    assert code == 2 and "Set EXPENSE_API_EMAIL and EXPENSE_API_PASSWORD" in out


def test_wrong_password_stops_with_exit_2(
    server: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pydantic import SecretStr

    monkeypatch.setattr(cli, "client", lambda settings: ExpenseClient(
        server, "agent@example.com", SecretStr("wrong password!!")))  # fmt: skip
    code, out = run(capsys, "call", "month_summary")
    assert code == 2 and "refused the agent's login" in out and "Expense API refused:" not in out


@pytest.fixture
def memory(monkeypatch: pytest.MonkeyPatch) -> Any:
    """chat / ask with an in-memory checkpointer (Postgres has its own test)."""
    from contextlib import contextmanager

    from langgraph.checkpoint.memory import InMemorySaver

    saver = InMemorySaver()

    @contextmanager
    def fake(settings: Any) -> Iterator[InMemorySaver]:
        yield saver

    monkeypatch.setattr(cli, "checkpointer", fake)
    return saver


def test_chat_asks_before_a_write_and_remembers(
    use_api: ExpenseClient, memory: Any, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    from langchain_core.messages import AIMessage
    from scripted import ScriptedModel, call, tool_calls

    model = ScriptedModel(
        tool_calls(call("add_transaction", kind="expense", amount=60, category="food")),
        AIMessage("Added ₹60.00 for food."),
        AIMessage("You have one transaction."),
    )
    monkeypatch.setattr(cli, "build_model", lambda settings: model)
    answers = iter(["add 60 for snacks", "y", "how many?", ""])
    code = cli.main(["chat"], ask=lambda prompt: next(answers))
    out = capsys.readouterr().out
    assert code == 0
    assert "✋ Add expense ₹60.00 · food" in out
    assert "agent> Added ₹60.00 for food." in out and "agent> You have one transaction." in out
    assert len(model.seen[2]) > len(model.seen[0])  # the 2nd question saw the 1st turn
    assert call_tool(use_api, "find_transactions", {}).content["total"] == 1


def test_a_waiting_approval_is_settled_first_in_the_next_run(
    use_api: ExpenseClient, memory: Any, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    from langchain_core.messages import AIMessage
    from scripted import ScriptedModel, call, tool_calls

    model = ScriptedModel(
        tool_calls(call("add_transaction", kind="expense", amount=75, category="food")),
        AIMessage("Not added."),
    )
    monkeypatch.setattr(cli, "build_model", lambda settings: model)

    def gone(prompt: str) -> str:
        raise KeyboardInterrupt  # the person closes the terminal at the question

    with pytest.raises(KeyboardInterrupt):
        cli.main(["ask", "add 75 food", "--thread", "t1"], ask=gone)
    later = iter(["n", ""])
    code = cli.main(["chat", "--thread", "t1"], ask=lambda prompt: next(later))
    out = capsys.readouterr().out
    assert code == 0 and "still waiting in thread 't1'" in out and "agent> Not added." in out
    assert call_tool(use_api, "find_transactions", {}).content["total"] == 0
