"""The language model that writes answers. One Protocol, two implementations:

  GeminiLLM  google-genai `generate_content` / `generate_content_stream` (network, key, cost)
  FakeLLM    offline: answers with the first sentence of source [1], cited. Lets the whole
             `ask` pipeline run without a key; it does not understand anything.

Failures the caller must know about, instead of a silently bad answer:
  the prompt was BLOCKED (safety filter)    -> LLMError
  the answer stopped at MAX_TOKENS          -> Generation.truncated = True
  stopped for SAFETY / RECITATION / ...     -> LLMError (the text may be partial or empty)
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Protocol

from google import genai
from google.genai import types

MAX_OUTPUT_TOKENS = 2048


@dataclass(frozen=True)
class Generation:
    text: str
    truncated: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    model: str

    def generate(
        self, system: str, prompt: str, on_text: Callable[[str], None] | None = None
    ) -> Generation:
        """Write a reply. With `on_text`, pieces of the text are passed to it as they arrive
        (streaming), and the full Generation is still returned at the end."""
        ...


class LLMError(Exception):
    """The model could not give a usable answer (blocked, failed, cut off for safety)."""


class GeminiLLM:
    def __init__(self, client: genai.Client, model: str) -> None:
        self.client = client
        self.model = model

    def generate(
        self, system: str, prompt: str, on_text: Callable[[str], None] | None = None
    ) -> Generation:
        config = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=MAX_OUTPUT_TOKENS
        )
        try:
            if on_text is None:
                response = self.client.models.generate_content(
                    model=self.model, contents=prompt, config=config
                )
                return _generation(response.text or "", [response])
            parts: list[str] = []
            responses = []
            for piece in self.client.models.generate_content_stream(
                model=self.model, contents=prompt, config=config
            ):
                responses.append(piece)
                _check_blocked(piece)
                if piece.text:
                    parts.append(piece.text)
                    on_text(piece.text)
            return _generation("".join(parts), responses)
        except genai.errors.APIError as error:
            raise LLMError(f"Gemini request failed: {error}") from error


def _check_blocked(response: types.GenerateContentResponse) -> None:
    feedback = response.prompt_feedback
    if feedback is not None and feedback.block_reason is not None:
        raise LLMError(f"Gemini blocked the request ({feedback.block_reason.name})")


def _generation(text: str, responses: list[types.GenerateContentResponse]) -> Generation:
    """Finish reason and token counts come with the LAST response (or the only one)."""
    if not responses:
        raise LLMError("Gemini returned nothing")
    last = responses[-1]
    _check_blocked(last)
    reason = last.candidates[0].finish_reason if last.candidates else None
    if reason not in (None, types.FinishReason.STOP, types.FinishReason.MAX_TOKENS):
        raise LLMError(f"Gemini stopped early ({reason.name})")
    usage = last.usage_metadata
    return Generation(
        text=text,
        truncated=reason == types.FinishReason.MAX_TOKENS,
        input_tokens=(usage.prompt_token_count or 0) if usage else 0,
        output_tokens=(usage.candidates_token_count or 0) if usage else 0,
    )


SOURCE_TEXT = re.compile(r'<source id="1"[^>]*>\n(.*?)\n</source>', re.DOTALL)
FIRST_SENTENCE = re.compile(r"(.+?[.!?])(\s|$)", re.DOTALL)


class FakeLLM:
    """Offline stand-in: quotes the first sentence of source [1] and cites it."""

    model = "fake-extractive"

    def __init__(self) -> None:
        self.calls = 0

    def generate(
        self, system: str, prompt: str, on_text: Callable[[str], None] | None = None
    ) -> Generation:
        self.calls += 1
        found = SOURCE_TEXT.search(prompt)
        if not found:
            text = "NOT_IN_DOCUMENTS"
        else:
            sentence = FIRST_SENTENCE.match(found.group(1).strip())
            text = f"{(sentence.group(1) if sentence else found.group(1)).strip()} [1]"
        for piece in _words(text) if on_text else ():
            on_text(piece)  # type: ignore[misc]
        return Generation(text, input_tokens=len(prompt) // 4, output_tokens=len(text) // 4)


def _words(text: str) -> Iterator[str]:
    for match in re.finditer(r"\S+\s*", text):
        yield match.group(0)
