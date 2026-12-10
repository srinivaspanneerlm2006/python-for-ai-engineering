"""What is stored: list documents (with chunk counts) and delete them."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.db import ChunkRow, DocumentRow


@dataclass(frozen=True)
class StoredDocument:
    key: str
    source: str
    title: str
    chunks: int
    embedding_model: str
    updated_at: datetime
    metadata: dict[str, Any]


def list_documents(
    sessions: sessionmaker[Session], source: str | None = None, limit: int = 50, offset: int = 0
) -> tuple[list[StoredDocument], int]:
    """One page of documents, newest first, and the total number that match."""
    chunk_count = (
        select(func.count()).where(ChunkRow.document_id == DocumentRow.id).scalar_subquery()
    )
    query = select(DocumentRow, chunk_count.label("chunks"))
    total_query = select(func.count()).select_from(DocumentRow)
    if source:
        query = query.where(DocumentRow.source == source)
        total_query = total_query.where(DocumentRow.source == source)
    query = query.order_by(DocumentRow.updated_at.desc(), DocumentRow.key)
    with sessions() as session:
        rows = session.execute(query.limit(limit).offset(offset)).all()
        total = session.scalar(total_query) or 0
    return [
        StoredDocument(row.key, row.source, row.title, chunks, row.embedding_model,
                       row.updated_at, dict(row.meta))
        for row, chunks in rows
    ], total  # fmt: skip


def delete_document(sessions: sessionmaker[Session], key: str) -> bool:
    """True if it existed. Its chunks go with it (ON DELETE CASCADE)."""
    with sessions.begin() as session:
        result = cast(
            CursorResult[Any], session.execute(delete(DocumentRow).where(DocumentRow.key == key))
        )
    return bool(result.rowcount)
