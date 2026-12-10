"""Retrieval: a question -> the chunks most likely to contain the answer.

Three ways, because each fails differently:

  vector   embedding of the question vs embeddings of chunks (cosine distance, HNSW)
           + finds paraphrases: "lie detection" ~ "verbal deception"
           - can miss exact names, codes and rare words ("CEFR", "BPMN", "JAIS")
  keyword  PostgreSQL full-text search (stemmed words, title weighted higher, GIN index)
           + exact terms, names, acronyms
           - no synonyms: "heart" never matches "cardiology"
  hybrid   both lists merged with Reciprocal Rank Fusion (RRF):
               score(chunk) = sum over lists of 1 / (60 + rank in that list)
           only RANKS are used, never the raw scores, because a cosine distance and a
           ts_rank are on different scales and cannot be added. 60 is the usual constant:
           it keeps one list's #1 from drowning everything else.

Keyword search uses OR between words (any word may match, more matches rank higher);
PostgreSQL's default AND would demand that every word of a long question appears.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from sqlalchemy import Select, String, func, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.db import ENGLISH, ChunkRow, DocumentRow
from doc_assistant.embeddings import Embedder

Mode = Literal["vector", "keyword", "hybrid"]
MODES: tuple[Mode, ...] = ("vector", "keyword", "hybrid")
RRF_K = 60


@dataclass(frozen=True)
class Filters:
    source: str | None = None  # "arxiv" or "file"
    document_keys: Sequence[str] = ()  # only these documents


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    document_key: str
    title: str
    page: int | None
    text: str
    score: float  # higher = better; meaning depends on the mode
    ranks: dict[str, int] = field(default_factory=dict)  # {"vector": 1, "keyword": 4}
    metadata: dict[str, Any] = field(default_factory=dict)


class Retriever:
    def __init__(self, sessions: sessionmaker[Session], embedder: Embedder, pool: int = 30) -> None:
        self.sessions = sessions
        self.embedder = embedder
        self.pool = pool  # candidates taken from EACH list before fusing

    def search(
        self, question: str, k: int = 5, mode: Mode = "hybrid", filters: Filters | None = None
    ) -> list[Hit]:
        if not question.strip():
            raise ValueError("the question is empty")
        if not 1 <= k <= 50:
            raise ValueError("k must be between 1 and 50")
        filters = filters or Filters()
        if mode == "vector":
            return self.vector(question, k, filters)
        if mode == "keyword":
            return self.keyword(question, k, filters)
        return fuse(
            {"vector": self.vector(question, self.pool, filters),
             "keyword": self.keyword(question, self.pool, filters)},
            k,
        )  # fmt: skip

    def vector(self, question: str, k: int, filters: Filters) -> list[Hit]:
        query_vector = self.embedder.embed_query(question)  # before the transaction
        distance = ChunkRow.embedding.cosine_distance(query_vector).label("distance")
        with self.sessions.begin() as session:
            # ef_search: how many graph neighbours HNSW explores (more = better recall,
            # slower). iterative_scan: with a WHERE filter, HNSW keeps searching until it
            # has k rows that pass the filter, instead of returning fewer (pgvector >= 0.8).
            session.execute(text("SET LOCAL hnsw.ef_search = 100"))
            session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
            rows = session.execute(
                _filtered(_columns(distance), filters).order_by(distance).limit(k)
            ).all()
        # relaxed_order may return rows slightly out of order: sort exactly here.
        hits = [_hit(row, 1.0 - row.distance) for row in rows]
        return _ranked(sorted(hits, key=lambda h: -h.score), "vector")

    def keyword(self, question: str, k: int, filters: Filters) -> list[Hit]:
        # plainto_tsquery gives 'word1' & 'word2' (AND); swapping & for | gives OR.
        query = func.replace(func.plainto_tsquery(ENGLISH, question).cast(String), "&", "|").cast(
            TSQUERY
        )
        rank = func.ts_rank_cd(ChunkRow.search, query, 32).label("rank")  # 32: rank/(rank+1)
        statement = _filtered(_columns(rank), filters).where(ChunkRow.search.op("@@")(query))
        with self.sessions() as session:
            rows = session.execute(statement.order_by(rank.desc(), ChunkRow.id).limit(k)).all()
        return _ranked([_hit(row, row.rank) for row in rows], "keyword")


def fuse(lists: dict[str, list[Hit]], k: int) -> list[Hit]:
    """Reciprocal Rank Fusion of several ranked lists of the same chunks."""
    scores: dict[int, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    hits: dict[int, Hit] = {}
    for name, ranked in lists.items():
        for rank, hit in enumerate(ranked, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank)
            ranks.setdefault(hit.chunk_id, {})[name] = rank
            hits.setdefault(hit.chunk_id, hit)
    best = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:k]
    return [replace(hits[i], score=scores[i], ranks=ranks[i]) for i in best]


def unique_documents(hits: Sequence[Hit]) -> list[str]:
    """Document keys in rank order, each once (several chunks may come from one document)."""
    return list(dict.fromkeys(hit.document_key for hit in hits))


# ---------- helpers ----------


def _columns(score: Any) -> Select[Any]:
    return select(
        ChunkRow.id, ChunkRow.page, ChunkRow.text,
        DocumentRow.key, DocumentRow.title, DocumentRow.meta, score,
    ).join(ChunkRow.document)  # fmt: skip


def _filtered(statement: Select[Any], filters: Filters) -> Select[Any]:
    if filters.source:
        statement = statement.where(DocumentRow.source == filters.source)
    if filters.document_keys:
        statement = statement.where(DocumentRow.key.in_(list(filters.document_keys)))
    return statement


def _hit(row: Any, score: float) -> Hit:
    return Hit(row.id, row.key, row.title, row.page, row.text, float(score), {}, dict(row.meta))


def _ranked(hits: list[Hit], name: str) -> list[Hit]:
    return [replace(hit, ranks={name: rank}) for rank, hit in enumerate(hits, start=1)]
