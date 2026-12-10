"""Embeddings: text -> a list of 768 numbers whose DIRECTION captures the meaning.

    "how do I store vectors in postgres"  ┐  point in similar directions
    "pgvector keeps embeddings in a table" ┘  (high cosine similarity)
    "chocolate cake recipe"                   points elsewhere

Two implementations behind one Protocol, so the rest of the code never knows which:
  GeminiEmbedder  the real thing (network, API key, costs a little)
  FakeEmbedder    offline and free: hashes words into the vector. Texts that share words
                  get similar vectors, which is enough for tests and for trying the
                  pipeline, but it knows nothing about meaning or synonyms.

gemini-embedding-2 rules (from Google's docs, checked 2026-12-10):
  * Several inputs in ONE request are AGGREGATED into a single embedding. To get one
    vector per chunk, every text is wrapped in its own `types.Content`.
  * No task_type parameter; the task goes into the text itself:
      document: "title: {title} | text: {chunk}"     query: "task: search result | query: {q}"
    Asymmetric on purpose: a question and the passage that answers it look different.
  * 768 dimensions are already normalized (length 1) by the API.
  * Input over 8,192 tokens is silently truncated; we warn if the API reports that.
"""

import hashlib
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from google import genai
from google.genai import types

from doc_assistant.config import EMBEDDING_DIM

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocumentText:
    title: str
    text: str


class Embedder(Protocol):
    model: str

    def embed_documents(self, items: Sequence[DocumentText]) -> list[list[float]]: ...

    def embed_query(self, question: str) -> list[float]: ...


class EmbeddingError(Exception):
    """The embedding service failed or answered something we cannot use."""


def document_prompt(item: DocumentText) -> str:
    return f"title: {item.title or 'none'} | text: {item.text}"


def query_prompt(question: str) -> str:
    return f"task: search result | query: {question}"


class GeminiEmbedder:
    def __init__(self, client: genai.Client, model: str, batch_size: int = 50) -> None:
        self.client = client
        self.model = model
        self.batch_size = batch_size
        self.input_tokens = 0  # as reported by the API; read by usage.MeteredEmbedder

    def embed_documents(self, items: Sequence[DocumentText]) -> list[list[float]]:
        texts = [document_prompt(item) for item in items]
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            vectors += self._embed(texts[start : start + self.batch_size])
        return vectors

    def embed_query(self, question: str) -> list[float]:
        return self._embed([query_prompt(question)])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        # One Content per text = one embedding per text (a plain list would be merged).
        contents = [types.Content(parts=[types.Part.from_text(text=t)]) for t in texts]
        try:
            response = self.client.models.embed_content(
                model=self.model,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
            )
        except genai.errors.APIError as error:
            raise EmbeddingError(f"Gemini embedding request failed: {error}") from error
        self.input_tokens += reported_tokens(response)
        if response.truncated:
            logger.warning("Gemini truncated at least one input (over the token limit)")
        vectors = [list(e.values or []) for e in response.embeddings or []]
        check_vectors(vectors, expected=len(texts))
        return vectors


def reported_tokens(response: types.EmbedContentResponse) -> int:
    """Tokens the API says it read: the usage total, else the per-text counts, else 0."""
    usage = response.usage_metadata
    if usage is not None and usage.prompt_token_count:
        return usage.prompt_token_count
    return sum(
        int(e.statistics.token_count or 0) for e in response.embeddings or [] if e.statistics
    )


def check_vectors(vectors: list[list[float]], expected: int) -> None:
    """Never store a wrong-sized or missing vector: fail loudly instead."""
    if len(vectors) != expected:
        raise EmbeddingError(f"asked for {expected} embeddings, got {len(vectors)}")
    for vector in vectors:
        if len(vector) != EMBEDDING_DIM:
            raise EmbeddingError(f"expected {EMBEDDING_DIM} numbers, got {len(vector)}")


WORD = re.compile(r"\w+")


class FakeEmbedder:
    """Deterministic "bag of words" vectors: each word adds 1 to a slot chosen by its hash.

    Same words -> similar vectors; no network; the same text always gives the same vector.
    `calls` counts texts embedded, so tests can prove unchanged documents are skipped.
    """

    model = "fake-bag-of-words"

    def __init__(self) -> None:
        self.calls = 0

    def embed_documents(self, items: Sequence[DocumentText]) -> list[list[float]]:
        self.calls += len(items)
        return [self.vector(f"{item.title} {item.text}") for item in items]

    def embed_query(self, question: str) -> list[float]:
        self.calls += 1
        return self.vector(question)

    @staticmethod
    def vector(text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIM
        for word in WORD.findall(text.lower()):
            slot = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest())
            vector[slot % EMBEDDING_DIM] += 1.0
        if not any(vector):
            vector[0] = 1.0  # no words at all: never a zero vector (cosine of zero is NaN)
        length = math.sqrt(sum(x * x for x in vector))
        return [x / length for x in vector]
