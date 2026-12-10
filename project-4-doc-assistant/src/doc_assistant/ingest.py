"""Ingest: documents -> chunks -> embeddings -> PostgreSQL. Safe to run again and again.

For each document (by its stable key):
    not in the database                         -> NEW: chunk, embed, insert
    same content_hash AND same embedding model  -> UNCHANGED: nothing to do (no API call!)
    text changed, or the embedding model changed -> UPDATED: re-chunk, re-embed, replace chunks

Each document is ONE transaction: its old chunks are replaced by the new ones together,
or (on any error) not at all. If the run stops halfway (network down, Ctrl+C), the
documents already saved stay saved, and the next run continues with the rest, because
their hashes now match. The embedding API is called BEFORE the transaction starts, so a
slow network never keeps a database transaction open.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.chunking import ChunkSettings, chunk_document
from doc_assistant.db import ChunkRow, DocumentRow, search_vector
from doc_assistant.documents import Document
from doc_assistant.embeddings import DocumentText, Embedder

Outcome = Literal["new", "updated", "unchanged"]


@dataclass
class IngestReport:
    new: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    chunks_embedded: int = 0

    def add(self, key: str, outcome: Outcome, chunks: int) -> None:
        getattr(self, outcome).append(key)
        self.chunks_embedded += chunks

    def summary(self) -> str:
        counts = (
            f"new {len(self.new)}, updated {len(self.updated)}, unchanged {len(self.unchanged)}"
        )
        return f"{counts}; chunks embedded: {self.chunks_embedded}"


class Ingestor:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        embedder: Embedder,
        chunking: ChunkSettings | None = None,
    ) -> None:
        self.sessions = sessions
        self.embedder = embedder
        self.chunking = chunking or ChunkSettings()

    def ingest(
        self,
        documents: Iterable[Document],
        progress: Callable[[str, Outcome], None] | None = None,
    ) -> IngestReport:
        report = IngestReport()
        for document in documents:
            outcome, chunks = self.ingest_one(document)
            report.add(document.key, outcome, chunks)
            if progress:
                progress(document.key, outcome)
        return report

    def ingest_one(self, document: Document) -> tuple[Outcome, int]:
        with self.sessions() as session:
            existing = session.scalar(select(DocumentRow).where(DocumentRow.key == document.key))
            if (
                existing is not None
                and existing.content_hash == document.content_hash
                and existing.embedding_model == self.embedder.model
            ):
                return "unchanged", 0

        chunks = chunk_document(document, self.chunking)
        vectors = self.embedder.embed_documents(
            [DocumentText(document.title, chunk.text) for chunk in chunks]
        )  # network call: outside the transaction

        with self.sessions.begin() as session:
            row = session.scalar(
                select(DocumentRow).where(DocumentRow.key == document.key).with_for_update()
            )
            outcome: Outcome = "updated" if row is not None else "new"
            if row is None:
                row = DocumentRow(key=document.key)
                session.add(row)
            row.source = document.source
            row.title = document.title
            row.meta = dict(document.metadata)
            row.content_hash = document.content_hash
            row.embedding_model = self.embedder.model
            row.updated_at = datetime.now(UTC)
            session.flush()  # a new row gets its id here
            # Delete the old chunks FIRST, explicitly. (Replacing row.chunks would let the
            # ORM insert the new ordinal 0 before deleting the old one: unique violation.)
            session.execute(delete(ChunkRow).where(ChunkRow.document_id == row.id))
            session.add_all(
                ChunkRow(
                    document_id=row.id,
                    ordinal=c.ordinal,
                    page=c.page,
                    text=c.text,
                    embedding=v,
                    search=search_vector(document.title, c.text),  # keyword index (M3)
                )
                for c, v in zip(chunks, vectors, strict=True)
            )
        return outcome, len(chunks)


@dataclass(frozen=True)
class Stats:
    documents: dict[str, int]
    chunks: int
    models: dict[str, int]


def stats(sessions: sessionmaker[Session]) -> Stats:
    with sessions() as session:
        by_source = session.execute(
            select(DocumentRow.source, func.count()).group_by(DocumentRow.source)
        ).all()
        by_model = session.execute(
            select(DocumentRow.embedding_model, func.count()).group_by(DocumentRow.embedding_model)
        ).all()
        chunks = session.scalar(select(func.count()).select_from(ChunkRow)) or 0
    return Stats(
        documents={source: count for source, count in by_source},
        chunks=chunks,
        models={model: count for model, count in by_model},
    )
