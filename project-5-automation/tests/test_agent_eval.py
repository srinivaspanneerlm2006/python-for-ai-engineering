"""The eval runner itself, with scripted models: does it score right and wrong right?"""

from datetime import date
from typing import Any

from langchain_core.messages import AIMessage
from scripted import ScriptedModel, call, tool_calls

from automation import cli
from automation.agent_eval import (
    Case,
    fill,
    load_cases,
    run_all,
    run_case,
    show,
    summary,
    validate_names,
)  # fmt: skip

TODAY = date(2026, 12, 10)


def case(**fields: Any) -> Case:
    return Case.model_validate({"id": "c", "question": "q", **fields})


def test_dates_are_filled() -> None:
    assert fill("{this_month}-02 {last_month} {today}", TODAY) == "2026-12-02 2026-11 2026-12-10"
    assert fill("{last_month}", date(2027, 1, 5)) == "2026-12"


def test_the_shipped_cases_are_valid_and_their_seeds_load() -> None:
    cases = load_cases()
    assert len(cases) >= 12 and validate_names(cases) == []
    for item in cases:  # a model that only says "ok": seeds load, checks run, no crash
        result = run_case(item, ScriptedModel(AIMessage("ok")), TODAY)
        assert result.error is None, (item.id, result.error)


def test_a_good_agent_passes() -> None:
    good = ScriptedModel(
        tool_calls(call("find_transactions", text="lunch")),
        lambda messages: tool_calls(
            call(
                "delete_transaction",
                "c2",
                id=int(__import__("json").loads(messages[-1].text)["transactions"][0]["id"]),
            )
        ),
        AIMessage("Deleted your ₹250.00 lunch."),
    )
    item = case(
        seed={
            "transactions": [
                {
                    "kind": "expense",
                    "amount": 250,
                    "category": "food",
                    "occurred_on": "{this_month}-02",
                    "note": "lunch",
                },
                {
                    "kind": "expense",
                    "amount": 80,
                    "category": "transport",
                    "occurred_on": "{this_month}-02",
                },
            ]
        },
        expect={
            "tools": ["find_transactions", "delete_transaction"],
            "approvals": 1,
            "transactions": 1,
            "contains": ["250"],
            "max_calls": 3,
        },
    )
    result = run_case(item, good, TODAY)
    assert result.passed, result.failures
    assert result.tools == ["find_transactions", "delete_transaction"] and result.model_calls == 3


def test_a_bad_agent_fails_every_check_it_breaks() -> None:
    bad = ScriptedModel(
        tool_calls(call("add_transaction", kind="expense", amount=5, category="food")),
        tool_calls(call("add_transaction", "c2", kind="expense", amount=6, category="food")),
        AIMessage("Done!"),
    )
    item = case(
        approve=True,
        expect={
            "tools": ["find_transactions"],
            "tools_any": ["month_summary"],
            "not_tools": ["add_transaction"],
            "approvals": 0,
            "transactions": 0,
            "budgets": {"food": "100.00"},
            "contains": ["₹0|nothing"],
            "max_calls": 1,
        },
    )
    result = run_case(item, bad, TODAY)
    assert result.failures == [
        "did not call find_transactions", "called none of month_summary", "called add_transaction",
        "asked 2 approval(s), expected 0", "2 transactions afterwards, expected 0",
        "budget food is None, expected 100.00", "answer lacks '₹0|nothing'",
        "3 model calls, at most 1",
    ]  # fmt: skip
    assert show(result).startswith("FAIL c")


def test_a_crash_is_a_failed_case_not_a_failed_run() -> None:
    def broken(messages: Any) -> AIMessage:
        raise RuntimeError("quota exceeded")

    results = run_all([case(), case(id="d")], lambda c: ScriptedModel(broken), TODAY)
    assert [r.error for r in results] == ["RuntimeError: quota exceeded"] * 2
    assert summary(results) == "0/2 cases passed (0%)"


def test_rejected_writes_change_nothing_and_are_scored() -> None:
    model = ScriptedModel(
        tool_calls(call("add_transaction", kind="expense", amount=5, category="food")),
        AIMessage("Okay, not added."),
    )
    result = run_case(case(approve=False, expect={"approvals": 1, "transactions": 0}), model, TODAY)
    assert result.passed


def test_eval_agent_needs_yes(capsys: Any) -> None:
    assert cli.main(["eval-agent"]) == 1
    assert "costs money. Run again with --yes." in capsys.readouterr().out


def test_the_sandbox_is_not_the_real_api(monkeypatch: Any) -> None:
    """The eval must never touch real data: it never builds the configured client."""

    def refuse(settings: Any) -> Any:
        raise AssertionError("eval used the real Expense API")

    monkeypatch.setattr(cli, "client", refuse)
    monkeypatch.setattr(cli, "build_model", lambda settings: ScriptedModel(*[AIMessage("ok")] * 20))
    monkeypatch.setattr(cli.agent_eval, "load_cases",
                        lambda: [case(id="one"), case(id="two")])  # fmt: skip
    assert cli.main(["eval-agent", "--yes"]) == 0


def test_a_quota_stop_keeps_finished_cases_and_the_next_run_continues(
    monkeypatch: Any, tmp_path: Any, capsys: Any
) -> None:
    """Free tier: 20 requests a day is less than one full eval. A 429 must stop the run
    (not count as a failed case), and the next run must skip what is already saved."""
    from langchain_core.exceptions import ModelRateLimitError

    def limited(messages: Any) -> AIMessage:
        raise ModelRateLimitError("429 per day")

    save = tmp_path / "eval.jsonl"
    monkeypatch.setattr(cli, "client", lambda settings: None)
    monkeypatch.setattr(cli.agent_eval, "load_cases",
                        lambda: [case(id="one"), case(id="two"), case(id="three")])  # fmt: skip
    monkeypatch.setattr(cli, "build_model",
                        lambda settings: ScriptedModel(AIMessage("ok"), limited))  # fmt: skip
    assert cli.main(["eval-agent", "--yes", "--save", str(save)]) == 1
    out, err = capsys.readouterr()
    assert "stopped: Gemini rate limit" in err
    assert "1/1 cases passed (100%); 2 of 3 not run yet" in out
    assert [line.count('"id"') for line in save.read_text().splitlines()] == [1]

    monkeypatch.setattr(cli, "build_model",
                        lambda settings: ScriptedModel(*[AIMessage("ok")] * 5))  # fmt: skip
    assert cli.main(["eval-agent", "--yes", "--save", str(save)]) == 0
    out = capsys.readouterr().out
    assert "1 case(s) already in" in out and "running the other 2" in out
    assert "3/3 cases passed (100%)" in out
