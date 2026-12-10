"""The JSON shapes of the API (request bodies and responses). Pydantic checks every request
against these before a route runs: a bad body never reaches our code."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from doc_assistant.answer import Answer
from doc_assistant.library import StoredDocument
from doc_assistant.retrieval import Hit, Mode

Source = Literal["arxiv", "file"]
Question = Field(min_length=1, max_length=2000, examples=["How are numbers read aloud?"])


class SearchRequest(BaseModel):
    question: str = Question
    k: int = Field(5, ge=1, le=50)
    mode: Mode = "hybrid"
    source: Source | None = None


class AskRequest(BaseModel):
    question: str = Question
    source: Source | None = None


class HitOut(BaseModel):
    chunk_id: int
    document_key: str
    title: str
    page: int | None
    text: str
    score: float
    ranks: dict[str, int]
    url: str

    @classmethod
    def of(cls, hit: Hit) -> HitOut:
        return cls(chunk_id=hit.chunk_id, document_key=hit.document_key, title=hit.title,
                   page=hit.page, text=hit.text, score=hit.score, ranks=hit.ranks,
                   url=link(hit.metadata))  # fmt: skip


class SearchResponse(BaseModel):
    mode: Mode
    embedder: str
    hits: list[HitOut]


class CitationOut(BaseModel):
    number: int
    document_key: str
    title: str
    page: int | None
    url: str


class AnswerOut(BaseModel):
    """status: answered (cited and checked) | unsupported (no valid citation: do not trust)
    | not_found (the documents do not contain the answer)."""

    question: str
    status: Literal["answered", "unsupported", "not_found"]
    text: str
    citations: list[CitationOut]
    sources: list[HitOut]
    warnings: list[str]
    model: str
    input_tokens: int
    output_tokens: int

    @classmethod
    def of(cls, answer: Answer) -> AnswerOut:
        return cls(
            question=answer.question, status=answer.status, text=answer.text,
            citations=[CitationOut(**vars(c)) for c in answer.citations],
            sources=[HitOut.of(h) for h in answer.sources], warnings=answer.warnings,
            model=answer.model, input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
        )  # fmt: skip


class DocumentOut(BaseModel):
    key: str
    source: Source
    title: str
    chunks: int
    embedding_model: str
    updated_at: datetime
    url: str

    @classmethod
    def of(cls, document: StoredDocument) -> DocumentOut:
        return cls(key=document.key, source=document.source, title=document.title,
                   chunks=document.chunks, embedding_model=document.embedding_model,
                   updated_at=document.updated_at, url=link(document.metadata))  # fmt: skip


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class UploadResult(BaseModel):
    key: str
    title: str
    outcome: Literal["new", "updated", "unchanged"]
    chunks_embedded: int


class Health(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]
    documents: int
    embedder: str | None
    llm: str | None
    problems: list[str]  # e.g. "GEMINI_API_KEY is not set": /ask and /search answer 503


class FieldError(BaseModel):
    field: str
    message: str


class Problem(BaseModel):
    """Every error (RFC 9457): clients check `type`, people read `detail`."""

    type: str = Field(examples=["/problems/not-found"])
    title: str
    status: int
    detail: str
    errors: list[FieldError] | None = None


def link(metadata: dict[str, Any]) -> str:
    return str(metadata.get("url") or metadata.get("path") or "")
