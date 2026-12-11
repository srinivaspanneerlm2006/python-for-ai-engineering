"""M6 cost logging: what is counted, where it goes, how it is reported."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from conftest import MemoryUsage
from langchain_core.messages import AIMessage, HumanMessage
from scripted import ScriptedModel

from automation.config import Settings
from automation.usage import MeteredModel, UsageLog, UsageTotal, report, tokens


def reply(text: str, tokens_in: int, tokens_out: int) -> AIMessage:
    usage = {"input_tokens": tokens_in, "output_tokens": tokens_out,
             "total_tokens": tokens_in + tokens_out}  # fmt: skip
    return AIMessage(text, usage_metadata=usage)  # type: ignore[arg-type]


def test_metered_model_records_each_call_and_returns_the_reply() -> None:
    sink = MemoryUsage()
    model = MeteredModel(
        ScriptedModel(reply("a", 1200, 80), AIMessage("b")), sink, "chat", "gemini-x"
    )
    assert model.invoke([HumanMessage("q")]).text == "a"
    assert model.invoke([HumanMessage("q")]).text == "b"
    assert sink.rows == [("chat", "gemini-x", 1200, 80), ("chat", "gemini-x", 0, 0)]  # no counts


def test_tokens_of_anything() -> None:
    assert tokens(reply("", 5, 6)) == (5, 6)
    assert tokens(object()) == (0, 0)


def test_cost_needs_both_prices() -> None:
    total = UsageTotal(date(2026, 12, 10), "chat", "m", 3, 2_000_000, 500_000)
    assert total.cost(Decimal("0.30"), Decimal("2.50")) == Decimal("1.85")
    assert total.cost(Decimal("0.30"), None) is None


def test_report() -> None:
    totals = [UsageTotal(date(2026, 12, 10), "chat", "gemini-x", 2, 3000, 200),
              UsageTotal(date(2026, 12, 11), "digest", "gemini-x", 1, 9000, 600)]  # fmt: skip
    text = report(totals, Decimal("0.30"), Decimal("2.50"))
    assert "2026-12-10  chat     gemini-x                   2     3,000      200  $0.0014" in text
    assert text.endswith("total: 3 calls, 12,000 input + 800 output tokens, $0.0056")
    assert "set PRICE_INPUT_PER_M" in report(totals, None, None)
    assert report([], None, None) == "No model calls recorded in this period."


def test_usage_log_in_postgres(pg_settings: Settings) -> None:
    log = UsageLog(pg_settings.conninfo("automation_test"))
    log.record("chat", "gemini-x", 100, 10)
    log.record("chat", "gemini-x", 50, 5)
    log.record("digest", "gemini-x", 900, 60)
    [chat, digest] = log.totals(days=1)
    assert (chat.purpose, chat.calls, chat.input_tokens, chat.output_tokens) == ("chat", 2, 150, 15)
    assert digest.purpose == "digest"
    assert log.totals(days=1, now=datetime.now(UTC) + timedelta(days=3)) == []


def test_a_failed_write_never_loses_the_answer(
    caplog: pytest.LogCaptureFixture, pg_settings: Settings
) -> None:
    log = UsageLog(pg_settings.conninfo("automation_test"))
    log.conninfo = pg_settings.conninfo("no_such_database")
    log.record("chat", "m", 1, 1)  # no exception
    assert "could not record usage" in caplog.text


def test_chat_is_metered(monkeypatch: Any, usage: MemoryUsage, api: Any) -> None:
    from contextlib import contextmanager

    from langgraph.checkpoint.memory import InMemorySaver

    from automation import cli

    saver = InMemorySaver()

    @contextmanager
    def fake(settings: Any) -> Any:
        yield saver

    monkeypatch.setattr(cli, "checkpointer", fake)
    monkeypatch.setattr(cli, "client", lambda settings: api)
    monkeypatch.setattr(cli, "build_model", lambda settings: ScriptedModel(reply("hi", 700, 20)))
    assert cli.main(["ask", "hello"]) == 0
    assert usage.rows == [("ask", Settings().agent_model, 700, 20)]
