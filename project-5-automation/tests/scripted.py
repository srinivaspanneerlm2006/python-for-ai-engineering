"""A fake LLM for tests: replies come from a script, and it records what it was sent."""

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage

Reply = AIMessage | Callable[[Sequence[AnyMessage]], AIMessage]


def call(name: str, call_id: str = "c1", **args: Any) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def tool_calls(*calls: dict[str, Any]) -> AIMessage:
    return AIMessage("", tool_calls=list(calls))


class ScriptedModel:
    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.seen: list[list[AnyMessage]] = []

    def invoke(self, messages: Sequence[AnyMessage], /) -> AIMessage:
        self.seen.append(list(messages))
        if not self.replies:
            raise AssertionError("the model was called more often than the script expects")
        reply = self.replies.pop(0)
        return reply if isinstance(reply, AIMessage) else reply(messages)
