"""The agent's LLM: Gemini through LangChain's ChatGoogleGenerativeAI, tools bound.

Why LangChain's Gemini class here, when Project 4 called google-genai directly: LangGraph
nodes pass LangChain messages around (AIMessage with tool_calls, ToolMessage). This class
converts them to Gemini's function_call / function_response parts and back, and keeps
Gemini's "thought signatures" on tool calls, which Gemini requires when the history is
sent back. Writing that converter ourselves is possible, but it is exactly the fiddly
part that breaks; the class still uses the google-genai SDK underneath.
"""

from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI

from automation.config import Settings
from automation.tools import TOOLS


def build_model(settings: Settings) -> Runnable[object, AIMessage]:
    if settings.gemini_api_key is None:
        raise RuntimeError("GEMINI_API_KEY is not set: put it in .env (see .env.example).")
    chat = ChatGoogleGenerativeAI(
        model=settings.agent_model,
        google_api_key=settings.gemini_api_key,
        temperature=0,  # tool choice and amounts should not be creative
        max_retries=settings.agent_max_retries,
        timeout=settings.agent_timeout_seconds,
    )
    return chat.bind_tools([tool.spec() for tool in TOOLS.values()])  # type: ignore[return-value]
