"""Token and cost logging: every model call leaves one row in `llm_usage` (PostgreSQL).

    agent / digest ─▶ MeteredModel.invoke ─▶ the real model (Gemini)
                            └─▶ UsageLog.record(purpose, model, input, output tokens)

MeteredModel has the same `invoke` as the model it wraps (the agent's ChatModel
protocol), so nothing else changes: the decorator pattern, as in Project 4. LangChain
puts the provider's token counts on each reply as `usage_metadata`.

Recording is best effort: if the database write fails the answer still goes out and a
warning is logged. Stored: time, purpose (chat / bot / digest / eval), model, token
counts. Never the question, the answer or any data.

Prices change and differ by model and tier, so none are built in: put the current USD
prices per 1M tokens in .env (PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M) and `automation
usage` turns tokens into cost.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

import psycopg
from langchain_core.messages import AIMessage, AnyMessage

from automation.agent import ChatModel

log = logging.getLogger(__name__)

USAGE_TABLE = """
CREATE TABLE IF NOT EXISTS llm_usage (
    id            bigserial PRIMARY KEY,
    at            timestamptz NOT NULL DEFAULT now(),
    purpose       text NOT NULL,
    model         text NOT NULL,
    input_tokens  integer NOT NULL,
    output_tokens integer NOT NULL
)"""


class UsageSink(Protocol):
    def record(self, purpose: str, model: str, input_tokens: int, output_tokens: int) -> None: ...


class UsageLog:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo
        with psycopg.connect(conninfo) as conn:
            conn.execute(USAGE_TABLE)

    def record(self, purpose: str, model: str, input_tokens: int, output_tokens: int) -> None:
        log.info("usage %s %s: tokens in=%s out=%s", purpose, model, input_tokens, output_tokens)
        try:
            with psycopg.connect(self.conninfo, connect_timeout=5) as conn:
                conn.execute(
                    "INSERT INTO llm_usage (purpose, model, input_tokens, output_tokens)"
                    " VALUES (%s, %s, %s, %s)",
                    (purpose, model, input_tokens, output_tokens),
                )
        except psycopg.Error as error:  # never lose an answer because of bookkeeping
            log.warning("could not record usage (%s): %s", purpose, error)

    def totals(self, days: int, now: datetime | None = None) -> list[UsageTotal]:
        since = (now or datetime.now(UTC)) - timedelta(days=days)
        with psycopg.connect(self.conninfo) as conn:
            rows = conn.execute(
                "SELECT at::date, purpose, model, count(*), sum(input_tokens), sum(output_tokens)"
                " FROM llm_usage WHERE at >= %s GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
                (since,),
            ).fetchall()
        return [UsageTotal(*row) for row in rows]


@dataclass(frozen=True)
class UsageTotal:
    day: date
    purpose: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int

    def cost(self, input_per_m: Decimal | None, output_per_m: Decimal | None) -> Decimal | None:
        if input_per_m is None or output_per_m is None:
            return None
        million = Decimal(1_000_000)
        return (self.input_tokens * input_per_m + self.output_tokens * output_per_m) / million


def tokens(message: Any) -> tuple[int, int]:
    """(input, output) tokens of a reply; (0, 0) when the provider sent none."""
    usage = getattr(message, "usage_metadata", None) or {}
    return int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


class MeteredModel:
    def __init__(self, inner: ChatModel, sink: UsageSink, purpose: str, model: str) -> None:
        self.inner = inner
        self.sink = sink
        self.purpose = purpose
        self.model = model

    def invoke(self, messages: Sequence[AnyMessage], /) -> AIMessage:
        reply = self.inner.invoke(messages)
        self.sink.record(self.purpose, self.model, *tokens(reply))
        return reply


def report(totals: Sequence[UsageTotal], input_per_m: Decimal | None,
           output_per_m: Decimal | None) -> str:  # fmt: skip
    if not totals:
        return "No model calls recorded in this period."
    lines = [f"{'day':<10}  {'purpose':<7}  {'model':<22} {'calls':>5} {'in':>9} {'out':>8}  cost"]
    total_cost: Decimal | None = Decimal(0)
    for t in totals:
        cost = t.cost(input_per_m, output_per_m)
        total_cost = None if cost is None or total_cost is None else total_cost + cost
        shown = "-" if cost is None else f"${cost:.4f}"
        lines.append(f"{t.day!s:<10}  {t.purpose:<7}  {t.model:<22} {t.calls:>5} "
                     f"{t.input_tokens:>9,} {t.output_tokens:>8,}  {shown}")  # fmt: skip
    calls = sum(t.calls for t in totals)
    used_in = sum(t.input_tokens for t in totals)
    used_out = sum(t.output_tokens for t in totals)
    summary = f"total: {calls} calls, {used_in:,} input + {used_out:,} output tokens"
    if total_cost is None:
        summary += " (set PRICE_INPUT_PER_M and PRICE_OUTPUT_PER_M in .env to see cost)"
    else:
        summary += f", ${total_cost:.4f}"
    return "\n".join([*lines, summary])
