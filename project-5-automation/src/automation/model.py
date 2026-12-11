"""The agent's LLM: Gemini through LangChain's ChatGoogleGenerativeAI, tools bound.

Why LangChain's Gemini class here, when Project 4 called google-genai directly: LangGraph
nodes pass LangChain messages around (AIMessage with tool_calls, ToolMessage). This class
converts them to Gemini's function_call / function_response parts and back, and keeps
Gemini's "thought signatures" on tool calls, which Gemini requires when the history is
sent back. Writing that converter ourselves is possible, but it is exactly the fiddly
part that breaks; the class still uses the google-genai SDK underneath.
"""

from langchain_core.messages import AIMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI

from automation.config import Settings
from automation.tools import TOOLS


def build_model(settings: Settings) -> Runnable[object, AIMessage]:
    """The agent's model: Gemini with the 9 tools bound."""
    chat = chat_model(settings)
    return chat.bind_tools([tool.spec() for tool in TOOLS.values()])  # type: ignore[return-value]


def chat_model(settings: Settings) -> ChatGoogleGenerativeAI:
    """Plain Gemini (no tools): the agent binds tools to it, the digest asks it for
    structured summaries."""
    if settings.gemini_api_key is None:
        raise RuntimeError("GEMINI_API_KEY is not set: put it in .env (see .env.example).")
    # No temperature: Gemini 3.x models use fixed sampling and ignore it (with a warning).
    return ChatGoogleGenerativeAI(
        model=settings.agent_model,
        google_api_key=settings.gemini_api_key,
        max_retries=settings.agent_max_retries,
        timeout=settings.agent_timeout_seconds,
        rate_limiter=pacing(settings.gemini_requests_per_minute),
    )


def pacing(per_minute: float | None) -> InMemoryRateLimiter | None:
    """Wait BEFORE a call instead of getting 429 after it. The free tier allows only a few
    requests per minute per model (5 for gemini-3.8-flash, seen live 2026-12-11). Without
    pacing the SDK gets 429, waits and retries: slow, and loud when retries run out.
    In-process only: the bot and a digest running at the same time share the quota."""
    if per_minute is None:
        return None
    return InMemoryRateLimiter(requests_per_second=per_minute / 60, max_bucket_size=1)
