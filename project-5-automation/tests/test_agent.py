"""The agent graph with a scripted model and the REAL Project 3 app behind the tools."""

import json
import logging
from datetime import date
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import SecretStr
from scripted import ScriptedModel, call, tool_calls

from automation.agent import MAX_TOOL_RESULT_CHARS, answer_text, build_agent
from automation.expense_client import ApiUnavailable, ExpenseClient
from automation.tools import TOOLS, call_tool

TODAY = date(2026, 12, 10)


def run(model: ScriptedModel, api: ExpenseClient, question: str, **kwargs: Any) -> dict[str, Any]:
    agent = build_agent(model, api, today=lambda: TODAY, **kwargs)
    return agent.invoke({"messages": [HumanMessage(question)], "steps": 0})


def tool_messages(state: dict[str, Any]) -> list[ToolMessage]:
    return [m for m in state["messages"] if isinstance(m, ToolMessage)]


def add(api: ExpenseClient, **args: Any) -> int:
    result = call_tool(api, "add_transaction", {"kind": "expense", "category": "food", **args})
    assert result.ok
    return int(result.content["added"]["id"])


def test_a_plain_answer_ends_after_one_model_call(api: ExpenseClient) -> None:
    model = ScriptedModel(AIMessage("Hello! Ask me about your expenses."))
    state = run(model, api, "hi")
    assert answer_text(state) == "Hello! Ask me about your expenses."
    assert state["steps"] == 1
    [sent] = model.seen
    assert isinstance(sent[0], SystemMessage) and "Today is 2026-12-10 (Thursday)" in sent[0].text
    assert sent[1] == HumanMessage("hi", id=sent[1].id)


def test_model_tools_model_loop(api: ExpenseClient) -> None:
    add(api, amount=250, occurred_on="2026-12-03", note="lunch")
    model = ScriptedModel(
        tool_calls(call("month_summary", month="2026-12")),
        AIMessage("You spent ₹250.00 on food in December."),
    )
    state = run(model, api, "How much on food this month?")
    [result] = tool_messages(state)
    assert result.name == "month_summary" and result.status == "success"
    assert json.loads(result.text)["expense_by_category"] == {"food": "250.00"}
    assert model.seen[1][-1] == result  # the model's 2nd call sees the tool result
    assert answer_text(state) == "You spent ₹250.00 on food in December." and state["steps"] == 2


def test_several_tool_calls_in_one_reply_are_all_answered(api: ExpenseClient) -> None:
    model = ScriptedModel(
        tool_calls(call("list_categories", "a"), call("budget_status", "b", month="2026-12")),
        AIMessage("done"),
    )
    results = tool_messages(run(model, api, "categories and budgets?"))
    assert [(m.tool_call_id, m.name) for m in results] == [("a", "list_categories"),
                                                            ("b", "budget_status")]  # fmt: skip


def test_the_model_can_correct_itself_from_an_error(api: ExpenseClient) -> None:
    model = ScriptedModel(
        tool_calls(call("find_transactions", month="December")),
        tool_calls(call("find_transactions", "c2", month="2026-12")),
        AIMessage("No transactions in December."),
    )
    first, second = tool_messages(run(model, api, "December?"))
    assert first.status == "error" and "must be a month like 2026-12" in first.text
    assert second.status == "success"


def test_an_approved_write_runs(api: ExpenseClient) -> None:
    asked: list[tuple[str, str]] = []
    model = ScriptedModel(
        tool_calls(
            call("add_transaction", kind="expense", amount=120, category="transport", note="auto")
        ),  # fmt: skip
        AIMessage("Added ₹120.00 for transport."),
    )
    state = run(model, api, "add 120 auto fare", approve=lambda t, s: asked.append((t, s)) or True)
    expected = f"Add expense ₹120.00 · transport · today ({date.today()}) · auto"
    assert asked == [("add_transaction", expected)]
    assert tool_messages(state)[0].status == "success"
    assert call_tool(api, "find_transactions", {}).content["total"] == 1


@pytest.mark.parametrize(
    ("approve", "message"),
    [(lambda tool, sentence: False, "The person rejected this action"),
     (None, "Changes are switched off")],
)  # fmt: skip
def test_a_write_without_approval_changes_nothing(
    api: ExpenseClient, approve: Any, message: str
) -> None:
    target = add(api, amount=99)
    model = ScriptedModel(tool_calls(call("delete_transaction", id=target)), AIMessage("ok"))
    [result] = tool_messages(run(model, api, "delete it", approve=approve))
    assert result.status == "error" and message in result.text
    assert call_tool(api, "find_transactions", {}).content["total"] == 1  # still there


def test_invalid_write_arguments_never_reach_the_person(api: ExpenseClient) -> None:
    asked: list[str] = []
    model = ScriptedModel(tool_calls(call("add_transaction", kind="expense", amount=-1,
                                          category="food")), AIMessage("sorry"))  # fmt: skip
    [result] = tool_messages(run(model, api, "add", approve=lambda t, s: asked.append(s) or True))
    assert asked == [] and "greater than 0" in result.text


def test_step_limit_stops_a_looping_model(api: ExpenseClient) -> None:
    loop = [tool_calls(call("list_categories", f"c{n}")) for n in range(3)]
    model = ScriptedModel(*loop)
    state = run(model, api, "loop forever", max_steps=3)
    assert len(model.seen) == 3  # never a 4th model call
    assert answer_text(state).startswith("I stopped after 3 steps")
    calls = [c["id"] for m in state["messages"] if isinstance(m, AIMessage) for c in m.tool_calls]
    answered = [m.tool_call_id for m in tool_messages(state)]
    assert sorted(calls) == sorted(answered)  # every tool call got an answer
    assert "step limit" in tool_messages(state)[-1].text


def test_server_down_stops_the_run() -> None:
    down = ExpenseClient(httpx.Client(base_url="http://127.0.0.1:1", timeout=2), "a@b.c",
                         SecretStr("x" * 10))  # fmt: skip
    model = ScriptedModel(tool_calls(call("month_summary")))
    with pytest.raises(ApiUnavailable):
        run(model, down, "summary")


def test_huge_tool_results_are_cut(api: ExpenseClient, monkeypatch: pytest.MonkeyPatch) -> None:
    big = TOOLS["list_categories"]
    monkeypatch.setitem(TOOLS, "list_categories", big.__class__(
        big.name, big.description, big.args, lambda api, args: "x" * 50_000))  # fmt: skip
    model = ScriptedModel(tool_calls(call("list_categories")), AIMessage("ok"))
    [result] = tool_messages(run(model, api, "categories"))
    assert len(result.text) == MAX_TOOL_RESULT_CHARS


def test_conversation_history_carries_over(api: ExpenseClient) -> None:
    model = ScriptedModel(AIMessage("First answer."), AIMessage("Second answer."))
    agent = build_agent(model, api, today=lambda: TODAY)
    first = agent.invoke({"messages": [HumanMessage("one")], "steps": 0})
    agent.invoke({"messages": [*first["messages"], HumanMessage("two")], "steps": 0})
    assert [m.text for m in model.seen[1][1:]] == ["one", "First answer.", "two"]


def test_graph_shape(api: ExpenseClient) -> None:
    graph = build_agent(ScriptedModel(), api).get_graph()
    assert set(graph.nodes) == {"__start__", "model", "tools", "give_up", "__end__"}
    edges = {(e.source, e.target) for e in graph.edges}
    expected = {("__start__", "model"), ("model", "tools"), ("tools", "model"),
                ("model", "give_up"), ("give_up", "__end__"), ("model", "__end__")}  # fmt: skip
    assert expected <= edges


def test_tool_specs_convert_to_gemini_declarations(caplog: pytest.LogCaptureFixture) -> None:
    from langchain_google_genai._function_utils import convert_to_genai_function_declarations

    with caplog.at_level(logging.WARNING):
        [tool] = convert_to_genai_function_declarations([t.spec() for t in TOOLS.values()])
    assert caplog.text == ""  # nothing Gemini would ignore
    declarations = {d.name: d for d in tool.function_declarations or []}
    assert set(declarations) == set(TOOLS)
    params = declarations["add_transaction"].parameters
    assert params is not None and params.properties is not None
    assert params.properties["amount"].type == "NUMBER"
    assert params.required == ["kind", "amount", "category"]
