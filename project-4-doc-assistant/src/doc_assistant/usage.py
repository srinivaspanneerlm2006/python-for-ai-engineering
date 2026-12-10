"""Token and cost logging: every model call that costs money leaves one row in `usage`.

    Assistant / Retriever / Ingestor ─▶ MeteredLLM / MeteredEmbedder ─▶ the real model
                                              └─▶ UsageLog.record() ─▶ usage table + log line

The wrappers have the same methods as the model they wrap (the LLM / Embedder protocols),
so no other code changes: this is the "decorator" pattern. Recording is best effort: if
the database write fails, the answer is still returned and a warning is logged, because
losing one usage row is better than losing the user's answer.

What is stored: time, operation, model, counts. Never the question or the document text.
Prices change and differ by model and tier, so they are NOT built in: put the current
prices (USD per 1M tokens) in .env and `doc-assistant usage` turns tokens into cost.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.db import UsageRow
from doc_assistant.embeddings import DocumentText, Embedder
from doc_assistant.llm import LLM, Generation

logger = logging.getLogger(__name__)
Operation = Literal["answer", "embed_documents", "embed_query"]


class UsageLog:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions

    def record(
        self, operation: Operation, model: str, items: int, characters: int,
        input_tokens: int | None, output_tokens: int | None = None,
    ) -> None:  # fmt: skip
        logger.info("usage %s %s: items=%s chars=%s tokens in=%s out=%s", operation, model,
                    items, characters, input_tokens, output_tokens)  # fmt: skip
        try:
            with self.sessions.begin() as session:
                session.add(UsageRow(operation=operation, model=model, items=items,
                                     characters=characters, input_tokens=input_tokens,
                                     output_tokens=output_tokens))  # fmt: skip
        except Exception as error:  # never lose an answer because of bookkeeping
            logger.warning("Could not record usage (%s): %s", operation, error)


class MeteredLLM:
    def __init__(self, inner: LLM, log: UsageLog) -> None:
        self.inner = inner
        self.log = log
        self.model = inner.model

    def generate(
        self, system: str, prompt: str, on_text: Callable[[str], None] | None = None
    ) -> Generation:
        generation = self.inner.generate(system, prompt, on_text)
        tokens = (generation.input_tokens or None, generation.output_tokens or None)
        self.log.record("answer", self.model, 1, len(system) + len(prompt), *tokens)
        return generation


class MeteredEmbedder:
    """Token counts come from the wrapped embedder's `input_tokens` counter when it has
    one (GeminiEmbedder adds up what the API reports); otherwise they are NULL."""

    def __init__(self, inner: Embedder, log: UsageLog) -> None:
        self.inner = inner
        self.log = log
        self.model = inner.model

    def embed_documents(self, items: Sequence[DocumentText]) -> list[list[float]]:
        before = self._tokens()
        vectors = self.inner.embed_documents(items)
        chars = sum(len(i.text) + len(i.title or "") for i in items)
        self.log.record("embed_documents", self.model, len(items), chars, self._spent(before))
        return vectors

    def embed_query(self, question: str) -> list[float]:
        before = self._tokens()
        vector = self.inner.embed_query(question)
        self.log.record("embed_query", self.model, 1, len(question), self._spent(before))
        return vector

    def _tokens(self) -> int | None:
        counted = getattr(self.inner, "input_tokens", None)
        return counted if isinstance(counted, int) else None

    def _spent(self, before: int | None) -> int | None:
        after = self._tokens()
        if before is None or after is None or after == before:
            return None  # not reported: unknown, not zero
        return after - before


def metered(
    embedder: Embedder, llm: LLM | None, sessions: sessionmaker[Session]
) -> tuple[Embedder, LLM | None]:
    log = UsageLog(sessions)
    return MeteredEmbedder(embedder, log), (MeteredLLM(llm, log) if llm else None)


# ---------- the report ----------


@dataclass(frozen=True)
class Prices:
    """USD per 1 million tokens. None = not configured."""

    input: float | None = None
    output: float | None = None
    embedding: float | None = None


@dataclass(frozen=True)
class UsageLine:
    day: date
    operation: str
    model: str
    calls: int
    items: int
    input_tokens: int
    output_tokens: int
    calls_without_tokens: int  # the API did not report tokens for these
    cost: float | None  # None: no price set, or tokens unknown


def usage_report(
    sessions: sessionmaker[Session], days: int, prices: Prices, today: date | None = None
) -> list[UsageLine]:
    since = (today or datetime.now(UTC).date()) - timedelta(days=days - 1)
    day = cast(func.timezone("UTC", UsageRow.created_at), Date)
    query = (
        select(
            day.label("day"), UsageRow.operation, UsageRow.model, func.count(),
            func.sum(UsageRow.items), func.coalesce(func.sum(UsageRow.input_tokens), 0),
            func.coalesce(func.sum(UsageRow.output_tokens), 0),
            func.count().filter(UsageRow.input_tokens.is_(None)),
        )
        .where(day >= since)
        .group_by(day, UsageRow.operation, UsageRow.model)
        .order_by(day, UsageRow.operation, UsageRow.model)
    )  # fmt: skip
    with sessions() as session:
        rows = session.execute(query).all()
    return [
        UsageLine(d, op, model, calls, items, tin, tout, unknown,
                  _cost(op, tin, tout, unknown, prices))
        for d, op, model, calls, items, tin, tout, unknown in rows
    ]  # fmt: skip


def _cost(
    operation: str, tokens_in: int, tokens_out: int, unknown: int, prices: Prices
) -> float | None:
    if unknown:
        return None  # some calls have no token count: a total would be too low
    if operation == "answer":
        if prices.input is None or prices.output is None:
            return None
        return (tokens_in * prices.input + tokens_out * prices.output) / 1_000_000
    return None if prices.embedding is None else tokens_in * prices.embedding / 1_000_000
