"""M3: writes wait for a person, and the wait survives a restart.

Every test runs the REAL Project 3 app behind the tools; the model is scripted."""

from typing import Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from scripted import ScriptedModel, call, tool_calls

from automation.agent import Approval, Conversation, PendingApproval, approved, build_agent
from automation.config import Settings
from automation.expense_client import ExpenseClient
from automation.memory import checkpointer
from automation.tools import call_tool


def conversation(model: ScriptedModel, api: ExpenseClient, saver: Any = None) -> Conversation:
    return Conversation(build_agent(model, api, saver or InMemorySaver()), "t")


def total(api: ExpenseClient) -> int:
    return int(call_tool(api, "find_transactions", {}).content["total"])


def add_call(amount: int, call_id: str = "c1") -> dict[str, Any]:
    return call("add_transaction", call_id, kind="expense", amount=amount, category="food")


def test_the_trap_resume_reruns_the_node_from_its_start() -> None:
    """Why approval and tools are two nodes: a write BEFORE interrupt() runs twice."""
    writes: list[str] = []

    class S(TypedDict):
        done: bool

    def naive(state: S) -> S:
        writes.append("write #1")
        if interrupt("approve write #2?"):
            writes.append("write #2")
        return {"done": True}

    graph = StateGraph(S)
    graph.add_node("naive", naive)
    graph.add_edge(START, "naive")
    graph.add_edge("naive", END)
    app = graph.compile(checkpointer=InMemorySaver())
    config: Any = {"configurable": {"thread_id": "x"}}
    app.invoke({"done": False}, config)
    app.invoke(Command(resume=True), config)
    assert writes == ["write #1", "write #1", "write #2"]  # the bug our design avoids


def test_a_write_pauses_with_its_preview_and_runs_after_yes(api: ExpenseClient) -> None:
    model = ScriptedModel(tool_calls(add_call(60)), AIMessage("Added ₹60.00."))
    chat = conversation(model, api)
    turn = chat.ask("add 60 food")
    assert turn.pending == Approval("add_transaction",
                                    turn.pending.preview if turn.pending else "", "c1")  # fmt: skip
    assert turn.pending is not None and turn.pending.preview.startswith("Add expense ₹60.00")
    assert total(api) == 0 and len(model.seen) == 1  # paused: nothing written yet
    done = chat.decide(True)
    assert done.pending is None and done.answer == "Added ₹60.00." and total(api) == 1


def test_no_writes_nothing(api: ExpenseClient) -> None:
    model = ScriptedModel(tool_calls(add_call(60)), AIMessage("Okay, not added."))
    chat = conversation(model, api)
    chat.ask("add 60 food")
    assert chat.decide(False).answer == "Okay, not added."
    assert total(api) == 0
    result = [m for m in chat.messages() if isinstance(m, ToolMessage)][-1]
    assert result.status == "error" and "rejected" in result.text


def test_two_writes_in_one_reply_each_run_exactly_once(api: ExpenseClient) -> None:
    """The trap, in our graph: two interrupts in one node, resumed twice. The approval
    node runs three times; the tools node once, after both answers."""
    model = ScriptedModel(tool_calls(add_call(10, "a"), add_call(20, "b")), AIMessage("done"))
    chat = conversation(model, api)
    first = chat.ask("add 10 and 20")
    assert first.pending is not None and first.pending.call_id == "a"
    second = chat.decide(True)
    assert second.pending is not None and second.pending.call_id == "b"
    assert total(api) == 0  # still nothing: tools has not run yet
    chat.decide(True)
    amounts = sorted(
        t["amount"] for t in call_tool(api, "find_transactions", {}).content["transactions"]
    )
    assert amounts == ["10.00", "20.00"]  # each once, not 10 twice


def test_mixed_answers_and_reads_in_the_same_reply(api: ExpenseClient) -> None:
    model = ScriptedModel(
        tool_calls(add_call(10, "a"), call("list_categories", "r"), add_call(20, "b")),
        AIMessage("done"),
    )
    chat = conversation(model, api)
    chat.ask("go")
    chat.decide(False)
    chat.decide(True)
    by_id = {m.tool_call_id: m for m in chat.messages() if isinstance(m, ToolMessage)}
    assert by_id["a"].status == "error" and by_id["r"].status == "success"
    assert by_id["b"].status == "success" and total(api) == 1


def test_reads_never_pause(api: ExpenseClient) -> None:
    model = ScriptedModel(tool_calls(call("month_summary")), AIMessage("₹0 this month."))
    assert conversation(model, api).ask("summary?").answer == "₹0 this month."


def test_invalid_write_and_missing_id_are_reported_without_asking(api: ExpenseClient) -> None:
    model = ScriptedModel(
        tool_calls(
            call("add_transaction", "bad", kind="expense", amount=-1, category="food"),
            call("delete_transaction", "gone", id=999_999),
        ),  # fmt: skip
        AIMessage("sorry"),
    )
    turn = conversation(model, api).ask("go")
    assert turn.pending is None and turn.answer == "sorry"  # nobody was asked
    results = [m.text for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert "greater than 0" in results[0] and "The Expense API refused" in results[1]


def test_a_new_question_is_refused_while_an_approval_waits(api: ExpenseClient) -> None:
    chat = conversation(ScriptedModel(tool_calls(add_call(5))), api)
    chat.ask("add 5")
    with pytest.raises(PendingApproval, match="First approve or reject: Add expense ₹5.00"):
        chat.ask("something else")
    with pytest.raises(PendingApproval, match="Nothing is waiting"):
        conversation(ScriptedModel(), api).decide(True)


def test_threads_are_separate(api: ExpenseClient) -> None:
    saver = InMemorySaver()
    model = ScriptedModel(AIMessage("one"), AIMessage("two"))
    agent = build_agent(model, api, saver)
    Conversation(agent, "alice").ask("hi from alice")
    Conversation(agent, "bob").ask("hi from bob")
    assert [m.text for m in model.seen[1][1:]] == ["hi from bob"]  # bob never saw alice
    assert len(Conversation(agent, "alice").messages()) == 2


def test_only_an_explicit_yes_counts() -> None:
    assert approved(True) and approved({"approved": True})
    for answer in (False, None, "yes", 1, {"approved": "true"}, {}):
        assert not approved(answer)


def test_a_conversation_needs_a_checkpointer(api: ExpenseClient) -> None:
    with pytest.raises(ValueError, match="checkpointer"):
        Conversation(build_agent(ScriptedModel(), api), "t")


# ---------- PostgreSQL: the approval survives a restart ----------


def test_a_waiting_approval_survives_a_restart(api: ExpenseClient, pg_settings: Settings) -> None:
    with checkpointer(pg_settings, "automation_test") as saver:  # "process 1"
        model = ScriptedModel(tool_calls(add_call(90)))
        Conversation(build_agent(model, api, saver), "chat-42").ask("add 90 food")
    # process 1 is gone: new connection, new graph, new model; only the thread id is known
    with checkpointer(pg_settings, "automation_test") as saver:  # "process 2"
        later = Conversation(build_agent(ScriptedModel(AIMessage("Added.")), api, saver),
                             "chat-42")  # fmt: skip
        waiting = later.pending()
        assert waiting is not None and waiting.preview.startswith("Add expense ₹90.00")
        assert total(api) == 0
        assert later.decide(True).answer == "Added." and total(api) == 1
        assert [m.type for m in later.messages()] == ["human", "ai", "tool", "ai"]


def test_a_failed_turn_is_closed_so_the_next_question_does_not_redo_it(api: ExpenseClient) -> None:
    """Seen live: "add 100 for snacks" failed (Gemini 503); the next question "what is my
    total?" made the model add the snacks too. A failed turn now ends with a note."""
    from langchain_core.exceptions import ModelError

    from automation.agent import FAILED_TURN

    def overloaded(messages: Any) -> AIMessage:
        raise ModelError("503 high demand")

    model = ScriptedModel(overloaded, AIMessage("You spent nothing yet."))
    chat = conversation(model, api)
    with pytest.raises(ModelError):
        chat.ask("add 100 for snacks")
    assert chat.pending() is None
    assert chat.messages()[-1].content == FAILED_TURN

    assert chat.ask("what is my total?").answer == "You spent nothing yet."
    sent = [m.content for m in model.seen[1][1:]]  # without the system prompt
    assert sent == ["add 100 for snacks", FAILED_TURN, "what is my total?"]


def test_a_failure_after_a_tool_call_marks_the_call_not_done(api: ExpenseClient) -> None:
    """A crash between a tool call and its result must not leave a tool call without an
    answer: Gemini rejects such a history on the next turn."""
    from langchain_core.exceptions import ModelError

    def overloaded(messages: Any) -> AIMessage:
        raise ModelError("503")

    model = ScriptedModel(tool_calls(call("month_summary", "c1", month="2026-12")), overloaded,
                          AIMessage("ok"))  # fmt: skip
    chat = conversation(model, api)
    with pytest.raises(ModelError):
        chat.ask("summary please")
    kinds = [type(m).__name__ for m in chat.messages()]
    assert kinds == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]
    assert chat.ask("hi").answer == "ok"
