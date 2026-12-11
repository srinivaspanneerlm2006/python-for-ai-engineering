"""Building the Gemini model: no network involved."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import SecretStr

from automation.config import Settings
from automation.model import build_model
from automation.tools import TOOLS


def test_needs_a_key() -> None:
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        build_model(Settings(_env_file=None, gemini_api_key=None))  # type: ignore[call-arg]


def test_binds_every_tool_with_settings() -> None:
    settings = Settings(_env_file=None, gemini_api_key=SecretStr("test-key-not-used"),  # type: ignore[call-arg]
                        agent_model="gemini-test", agent_max_retries=2)  # fmt: skip
    model = build_model(settings)
    bound = model.kwargs["tools"]  # type: ignore[attr-defined]
    # Stored as given; LangChain converts them to Gemini declarations for each request
    # (that conversion is checked in test_agent.py).
    assert bound == [tool.spec() for tool in TOOLS.values()]
    chat = model.bound  # type: ignore[attr-defined]
    assert (chat.model, chat.max_retries, chat.rate_limiter) == ("gemini-test", 2, None)
    assert "test-key-not-used" not in repr(chat)  # the key never shows in logs


def test_empty_values_in_env_mean_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """.env.example ships `PRICE_INPUT_PER_M=` etc. empty: that must mean "not set"."""
    for name in (
        "GEMINI_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "PRICE_INPUT_PER_M",
        "PRICE_OUTPUT_PER_M",
        "EXPENSE_API_EMAIL",
        "TELEGRAM_ALLOWED_USER_IDS",
    ):
        monkeypatch.setenv(name, "")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.price_input_per_m is None and settings.gemini_api_key is None
    assert settings.telegram_allowed_user_ids == frozenset()


def test_pacing_for_the_free_tier() -> None:
    from langchain_core.rate_limiters import InMemoryRateLimiter

    from automation.model import pacing

    assert pacing(None) is None
    limiter = pacing(5)
    assert isinstance(limiter, InMemoryRateLimiter)
    assert limiter.requests_per_second == 5 / 60 and limiter.max_bucket_size == 1
    settings = Settings(_env_file=None, gemini_api_key=SecretStr("k"),  # type: ignore[call-arg]
                        gemini_requests_per_minute=5)  # fmt: skip
    assert build_model(settings).bound.rate_limiter is not None  # type: ignore[attr-defined]


def test_cli_explains_a_rate_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], api: Any
) -> None:
    from langchain_core.exceptions import ModelRateLimitError
    from langgraph.checkpoint.memory import InMemorySaver
    from scripted import ScriptedModel

    from automation import cli

    def limited(messages: Any) -> Any:
        raise ModelRateLimitError("429 RESOURCE_EXHAUSTED ... (a very long message)")

    @contextmanager
    def fake(settings: Any) -> Iterator[InMemorySaver]:
        yield InMemorySaver()

    monkeypatch.setattr(cli, "checkpointer", fake)
    monkeypatch.setattr(cli, "client", lambda settings: api)
    monkeypatch.setattr(cli, "build_model", lambda settings: ScriptedModel(limited))
    assert cli.main(["ask", "hi"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: Gemini rate limit reached") and "Traceback" not in err
