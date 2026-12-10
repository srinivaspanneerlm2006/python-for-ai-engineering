"""Embedders, without any network: Gemini is tested through a stub client."""

import math
from typing import Any

import pytest
from google import genai
from google.genai import types

from doc_assistant.config import EMBEDDING_DIM
from doc_assistant.embeddings import (
    DocumentText,
    EmbeddingError,
    FakeEmbedder,
    GeminiEmbedder,
)


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # both have length 1


class StubModels:
    """Records every embed_content call and answers like the API would."""

    def __init__(self, dim: int = EMBEDDING_DIM, count_delta: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.dim = dim
        self.count_delta = count_delta
        self.error: Exception | None = None

    def embed_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self.error:
            raise self.error
        n = len(contents) + self.count_delta
        return types.EmbedContentResponse(
            embeddings=[types.ContentEmbedding(values=[float(i)] * self.dim) for i in range(n)]
        )


class StubClient:
    def __init__(self, models: StubModels) -> None:
        self.models = models


def gemini(models: StubModels, batch_size: int = 50) -> GeminiEmbedder:
    return GeminiEmbedder(StubClient(models), "gemini-embedding-2", batch_size)  # type: ignore[arg-type]


def test_each_text_is_its_own_content_so_it_gets_its_own_vector() -> None:
    """gemini-embedding-2 MERGES a plain list of strings into one vector."""
    models = StubModels()
    vectors = gemini(models).embed_documents([DocumentText("T", "one"), DocumentText("T", "two")])
    [call] = models.calls
    assert all(isinstance(c, types.Content) for c in call["contents"])
    assert [c.parts[0].text for c in call["contents"]] == [
        "title: T | text: one",
        "title: T | text: two",
    ]
    assert call["config"].output_dimensionality == EMBEDDING_DIM
    assert call["model"] == "gemini-embedding-2"
    assert len(vectors) == 2 and len(vectors[0]) == EMBEDDING_DIM


def test_documents_without_title_and_queries_use_the_documented_prefixes() -> None:
    models = StubModels()
    embedder = gemini(models)
    embedder.embed_documents([DocumentText("", "body")])
    embedder.embed_query("what is pgvector?")
    texts = [call["contents"][0].parts[0].text for call in models.calls]
    assert texts == ["title: none | text: body", "task: search result | query: what is pgvector?"]


def test_requests_are_split_into_batches() -> None:
    models = StubModels()
    vectors = gemini(models, batch_size=3).embed_documents(
        [DocumentText("t", str(i)) for i in range(7)]
    )
    assert [len(call["contents"]) for call in models.calls] == [3, 3, 1]
    assert len(vectors) == 7


@pytest.mark.parametrize(
    ("models", "message"),
    [
        (StubModels(dim=3072), "expected 768 numbers, got 3072"),
        (StubModels(count_delta=-1), "asked for 2 embeddings, got 1"),
    ],
)
def test_wrong_answers_are_refused(models: StubModels, message: str) -> None:
    with pytest.raises(EmbeddingError, match=message):
        gemini(models).embed_documents([DocumentText("t", "a"), DocumentText("t", "b")])


def test_api_errors_become_embedding_errors() -> None:
    models = StubModels()
    models.error = genai.errors.ClientError(429, {"error": {"message": "quota exceeded"}})
    with pytest.raises(EmbeddingError, match="Gemini embedding request failed"):
        gemini(models).embed_query("q")


def test_fake_vectors_are_normalized_and_repeatable() -> None:
    vector = FakeEmbedder.vector("pgvector stores vectors")
    assert len(vector) == EMBEDDING_DIM
    assert math.isclose(sum(x * x for x in vector), 1.0)
    assert vector == FakeEmbedder.vector("pgvector stores vectors")
    assert math.isclose(sum(x * x for x in FakeEmbedder.vector("...")), 1.0)  # never zero


def test_fake_similarity_follows_shared_words() -> None:
    query = FakeEmbedder.vector("how does pgvector store vectors")
    close = FakeEmbedder.vector("pgvector can store vectors in postgres")
    far = FakeEmbedder.vector("a recipe for chocolate cake")
    assert cosine(query, close) > cosine(query, far)


def test_fake_counts_texts() -> None:
    fake = FakeEmbedder()
    fake.embed_documents([DocumentText("t", "a"), DocumentText("t", "b")])
    fake.embed_query("q")
    assert fake.calls == 3
