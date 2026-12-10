"""Building the Gemini model: no network involved."""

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
    assert (chat.model, chat.temperature, chat.max_retries) == ("gemini-test", 0, 2)
    assert "test-key-not-used" not in repr(chat)  # the key never shows in logs
