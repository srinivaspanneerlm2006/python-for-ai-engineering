"""Token and cost logging."""

from datetime import date
from typing import Any

import pytest
from google.genai import types
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.db import UsageRow
from doc_assistant.embeddings import DocumentText, FakeEmbedder, reported_tokens
from doc_assistant.llm import FakeLLM, Generation
from doc_assistant.usage import (
    MeteredEmbedder,
    MeteredLLM,
    Prices,
    UsageLog,
    _cost,
    usage_report,
)  # fmt: skip


class CountingEmbedder(FakeEmbedder):
    """Like GeminiEmbedder: keeps an `input_tokens` counter of what the API reported."""

    def __init__(self) -> None:
        super().__init__()
        self.input_tokens = 0

    def embed_documents(self, items: Any) -> list[list[float]]:
        self.input_tokens += 7 * len(items)
        return super().embed_documents(items)


class ScriptedLLM:
    model = "scripted"

    def generate(self, system: str, prompt: str, on_text: Any = None) -> Generation:
        return Generation("ok [1]", input_tokens=1000, output_tokens=50)


def rows(sessions: sessionmaker[Session]) -> list[tuple[Any, ...]]:
    with sessions() as session:
        found = session.execute(select(UsageRow).order_by(UsageRow.id)).scalars()
        return [(r.operation, r.model, r.items, r.characters, r.input_tokens, r.output_tokens)
                for r in found]  # fmt: skip


@pytest.mark.postgres
def test_answers_and_embeddings_are_recorded(pg_sessions: sessionmaker[Session]) -> None:
    log = UsageLog(pg_sessions)
    result = MeteredLLM(ScriptedLLM(), log).generate("rules", "prompt text")
    assert result.text == "ok [1]"  # passed through unchanged
    MeteredEmbedder(CountingEmbedder(), log).embed_documents(
        [DocumentText("T", "abc"), DocumentText("", "de")]
    )
    MeteredEmbedder(FakeEmbedder(), log).embed_query("hello")  # no counter: tokens unknown
    assert rows(pg_sessions) == [
        ("answer", "scripted", 1, 16, 1000, 50),
        ("embed_documents", "fake-bag-of-words", 2, 6, 14, None),
        ("embed_query", "fake-bag-of-words", 1, 5, None, None),
    ]


def test_a_failed_usage_write_never_loses_the_answer(caplog: pytest.LogCaptureFixture) -> None:
    unreachable = sessionmaker(create_engine("postgresql+psycopg://x:y@127.0.0.1:1/none"))
    result = MeteredLLM(FakeLLM(), UsageLog(unreachable)).generate("s", "no sources")
    assert result.text == "NOT_IN_DOCUMENTS"
    assert "Could not record usage" in caplog.text


@pytest.mark.postgres
def test_report_groups_by_day_and_prices_tokens(pg_sessions: sessionmaker[Session]) -> None:
    log = UsageLog(pg_sessions)
    for _ in range(2):
        log.record("answer", "gemini-x", 1, 100, 1_000_000, 200_000)
    log.record("embed_query", "emb", 1, 10, None)
    prices = Prices(input=0.5, output=3.0, embedding=0.15)
    report = {(r.operation, r.model): r for r in usage_report(pg_sessions, 1, prices)}
    answer = report[("answer", "gemini-x")]
    assert (answer.calls, answer.input_tokens, answer.output_tokens) == (2, 2_000_000, 400_000)
    assert answer.cost == pytest.approx(2 * 0.5 + 0.4 * 3.0)
    query = report[("embed_query", "emb")]
    assert query.calls_without_tokens == 1 and query.cost is None  # unknown, not $0
    assert usage_report(pg_sessions, 1, prices, today=date(2030, 1, 1)) == []


def test_cost_needs_prices_and_tokens() -> None:
    assert _cost("answer", 10, 10, 0, Prices()) is None
    assert _cost("answer", 10, 10, 0, Prices(input=1.0)) is None  # output price missing
    assert _cost("embed_documents", 2_000_000, 0, 0, Prices(embedding=0.1)) == pytest.approx(0.2)
    assert _cost("embed_documents", 100, 0, 1, Prices(embedding=0.1)) is None


def test_embedding_tokens_from_the_api_response() -> None:
    total = types.EmbedContentResponse(
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=42)
    )
    stats = types.ContentEmbeddingStatistics
    per_text = types.EmbedContentResponse(embeddings=[
        types.ContentEmbedding(values=[1.0], statistics=stats(token_count=3)),
        types.ContentEmbedding(values=[1.0], statistics=stats(token_count=4)),
    ])  # fmt: skip
    assert reported_tokens(total) == 42
    assert reported_tokens(per_text) == 7
    assert reported_tokens(types.EmbedContentResponse()) == 0


@pytest.mark.postgres
def test_cli_usage(
    pg_sessions: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    from conftest import scratch_database

    from doc_assistant.cli import main
    from doc_assistant.config import Settings

    monkeypatch.setenv("POSTGRES_DB", scratch_database(Settings()))
    assert main(["usage"]) == 0
    assert "No model calls in the last 30 days." in capsys.readouterr().out
    UsageLog(pg_sessions).record("answer", "gemini-x", 1, 100, 2000, 100)
    monkeypatch.setenv("PRICE_INPUT_PER_MILLION", "1")
    monkeypatch.setenv("PRICE_OUTPUT_PER_MILLION", "10")
    assert main(["usage", "--days", "7"]) == 0
    out = capsys.readouterr().out
    assert "answer" in out and "gemini-x" in out and "total cost: $0.0030" in out
