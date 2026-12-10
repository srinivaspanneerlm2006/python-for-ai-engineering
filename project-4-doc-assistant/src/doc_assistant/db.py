"""Tables (SQLAlchemy 2.0). The schema itself is created by Alembic migrations.

    documents  one row per Document (key is unique)       content_hash + embedding_model
       │                                                   decide whether to re-embed
       └─< chunks  one row per Chunk, ON DELETE CASCADE    text, page, embedding vector(768)

chunks.search is a tsvector for KEYWORD search (M3): the chunk's words, stemmed
("embeddings" -> "embed"), with the document title weighted higher (A) than the text (B).
GIN index on it = an inverted index: word -> the chunks that contain it.

HNSW index on chunks.embedding with cosine distance:
  without it, a search compares the question with EVERY chunk (exact, slow at millions);
  HNSW is a graph of "nearby" vectors that finds the closest ones in a few hops
  (approximate: may very rarely miss one, but stays fast as the table grows).
"""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    literal_column,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, deferred, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement

from doc_assistant.config import EMBEDDING_DIM


class Base(DeclarativeBase):
    pass


class DocumentRow(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(500), unique=True)
    source: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))
    # Vectors from different models live in different "spaces" and cannot be compared,
    # so we remember which model made them; a model change forces re-embedding.
    embedding_model: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # passive_deletes: deleting a document lets the DATABASE delete its chunks (CASCADE)
    chunks: Mapped[list[ChunkRow]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (CheckConstraint("source IN ('arxiv', 'file')", name="source_known"),)


class ChunkRow(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    ordinal: Mapped[int]
    page: Mapped[int | None]
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    # deferred: never loaded unless asked for; only the database uses it.
    search: Mapped[Any] = deferred(mapped_column(TSVECTOR, nullable=False))

    document: Mapped[DocumentRow] = relationship(back_populates="chunks")

    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_chunks_document_ordinal"),
        CheckConstraint("ordinal >= 0", name="ordinal_not_negative"),
        CheckConstraint("page IS NULL OR page >= 1", name="page_positive"),
        CheckConstraint("length(text) > 0", name="text_not_empty"),
        Index("ix_chunks_search_gin", "search", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class UsageRow(Base):
    """One row per model call that costs money: what was used, never what was asked.
    Token counts are NULL when the API did not report them (we do not guess)."""

    __tablename__ = "usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    operation: Mapped[str] = mapped_column(String(30))  # answer | embed_documents | embed_query
    model: Mapped[str] = mapped_column(String(100))
    items: Mapped[int]  # texts embedded, or 1 answer
    characters: Mapped[int]  # characters sent
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]

    __table_args__ = (
        CheckConstraint(
            "operation IN ('answer', 'embed_documents', 'embed_query')", name="operation_known"
        ),
        CheckConstraint("items >= 0 AND characters >= 0", name="counts_not_negative"),
    )


# Text search configuration: English stemming + stop words ("the", "and" are ignored).
# Written as SQL, not a bound parameter: to_tsvector() needs the type regconfig.
ENGLISH: ColumnElement[Any] = literal_column("'english'::regconfig")


def search_vector(title: str, text: str) -> ColumnElement[Any]:
    """SQL that builds chunks.search: title words weigh more (A) than text words (B)."""
    return func.setweight(func.to_tsvector(ENGLISH, title), literal_column("'A'")).op("||")(
        func.setweight(func.to_tsvector(ENGLISH, text), literal_column("'B'"))
    )


def make_engine(url: URL) -> Engine:
    return create_engine(url, pool_pre_ping=True)
