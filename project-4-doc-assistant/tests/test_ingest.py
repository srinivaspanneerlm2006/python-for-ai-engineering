"""Ingest into the real pgvector database (test copy), with the offline fake embedder."""

from pathlib import Path

import pytest
from conftest import migrate, scratch_database
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.chunking import ChunkSettings
from doc_assistant.cli import main
from doc_assistant.config import Settings
from doc_assistant.db import ChunkRow, DocumentRow
from doc_assistant.documents import Document, Section
from doc_assistant.embeddings import DocumentText, EmbeddingError, FakeEmbedder
from doc_assistant.ingest import Ingestor, stats
from doc_assistant.loaders import load_files

pytestmark = pytest.mark.postgres
FILES = Path(__file__).parent / "fixtures" / "files"


def note(key: str, text: str, title: str = "Note") -> Document:
    return Document(f"file:{key}", "file", title, (Section(text),))


def chunk_rows(sessions: sessionmaker[Session], key: str) -> list[ChunkRow]:
    with sessions() as session:
        query = select(ChunkRow).join(DocumentRow).where(DocumentRow.key == key)
        return list(session.scalars(query.order_by(ChunkRow.ordinal)))


def test_ingest_stores_documents_chunks_and_vectors(pg_sessions: sessionmaker[Session]) -> None:
    fake = FakeEmbedder()
    report = Ingestor(pg_sessions, fake).ingest(load_files(FILES).documents)
    assert sorted(report.new) == [
        "file:guide.pdf",
        "file:notes/plain.txt",
        "file:notes/rag.md",
        "file:report.pdf",
    ]
    guide = chunk_rows(pg_sessions, "file:guide.pdf")
    assert [(c.ordinal, c.page) for c in guide] == [(0, 1), (1, 2)]
    assert len(guide[0].embedding) == 768
    assert list(guide[0].embedding) == pytest.approx(
        FakeEmbedder.vector(f"RAG Field Guide {guide[0].text}")
    )
    with pg_sessions() as session:
        row = session.scalars(select(DocumentRow).where(DocumentRow.key == "file:guide.pdf")).one()
    assert row.meta == {"path": "guide.pdf", "pages": "2"}
    assert row.embedding_model == "fake-bag-of-words"
    assert report.chunks_embedded == fake.calls


def test_running_again_embeds_nothing(pg_sessions: sessionmaker[Session]) -> None:
    documents = load_files(FILES).documents
    Ingestor(pg_sessions, FakeEmbedder()).ingest(documents)
    second = FakeEmbedder()
    report = Ingestor(pg_sessions, second).ingest(documents)
    assert len(report.unchanged) == 4 and not report.new and not report.updated
    assert second.calls == 0  # no API call = no cost


def test_changed_text_replaces_all_chunks(pg_sessions: sessionmaker[Session]) -> None:
    ingestor = Ingestor(pg_sessions, FakeEmbedder(), ChunkSettings(max_chars=100, overlap_chars=0))
    long_text = " ".join(f"word{i}" for i in range(80))
    ingestor.ingest([note("a.md", long_text)])
    assert len(chunk_rows(pg_sessions, "file:a.md")) > 3
    report = ingestor.ingest([note("a.md", "Now it is short.")])
    assert report.updated == ["file:a.md"]
    [only] = chunk_rows(pg_sessions, "file:a.md")
    assert only.text == "Now it is short." and only.ordinal == 0


class RenamedModel(FakeEmbedder):
    model = "another-model"


def test_a_new_embedding_model_re_embeds_everything(pg_sessions: sessionmaker[Session]) -> None:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([note("a.md", "text")])
    report = Ingestor(pg_sessions, RenamedModel()).ingest([note("a.md", "text")])
    assert report.updated == ["file:a.md"]  # vectors from two models cannot be mixed
    assert stats(pg_sessions).models == {"another-model": 1}


class FailingEmbedder(FakeEmbedder):
    def embed_documents(self, items: list[DocumentText]) -> list[list[float]]:  # type: ignore[override]
        if any("BOOM" in item.text for item in items):
            raise EmbeddingError("network down")
        return super().embed_documents(items)


def test_a_failure_keeps_old_chunks_and_finished_documents(
    pg_sessions: sessionmaker[Session],
) -> None:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([note("b.md", "old text")])
    ingestor = Ingestor(pg_sessions, FailingEmbedder())
    with pytest.raises(EmbeddingError):
        ingestor.ingest(
            [note("a.md", "fine"), note("b.md", "BOOM new text"), note("c.md", "later")]
        )
    assert [c.text for c in chunk_rows(pg_sessions, "file:b.md")] == ["old text"]  # untouched
    assert stats(pg_sessions).documents == {"file": 2}  # a.md saved, c.md never reached
    report = Ingestor(pg_sessions, FakeEmbedder()).ingest(
        [note("a.md", "fine"), note("b.md", "BOOM new text"), note("c.md", "later")]
    )
    assert report.unchanged == ["file:a.md"] and report.updated == ["file:b.md"]  # resumes


def test_nearest_neighbour_search_uses_cosine_distance(pg_sessions: sessionmaker[Session]) -> None:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([
        note("pg.md", "pgvector stores embeddings inside postgres tables"),
        note("cake.md", "bake the chocolate cake for forty minutes"),
        note("py.md", "python lists and dictionaries"),
    ])  # fmt: skip
    query = FakeEmbedder.vector("where are embeddings stored in postgres")
    with pg_sessions() as session:
        rows = session.execute(
            select(DocumentRow.key, ChunkRow.embedding.cosine_distance(query).label("d"))
            .join(ChunkRow.document)
            .order_by("d")
        ).all()
    assert rows[0].key == "file:pg.md"
    assert rows[0].d < rows[1].d


def test_hnsw_index_is_used_for_ordering(pg_sessions: sessionmaker[Session]) -> None:
    with pg_sessions() as session:
        session.execute(text("SET LOCAL enable_seqscan = off"))  # tiny table: force the choice
        plan = "\n".join(session.scalars(text(
            "EXPLAIN SELECT id FROM chunks ORDER BY embedding <=> "
            "(SELECT array_fill(0.1, ARRAY[768])::vector) LIMIT 5"
        )))  # fmt: skip
    assert "ix_chunks_embedding_hnsw" in plan


def test_deleting_a_document_deletes_its_chunks(pg_sessions: sessionmaker[Session]) -> None:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([note("a.md", "text")])
    with pg_sessions.begin() as session:
        session.execute(text("DELETE FROM documents"))
    assert stats(pg_sessions).chunks == 0


@pytest.mark.parametrize(
    "bad_sql",
    [
        "INSERT INTO documents (key, source, title, metadata, content_hash, embedding_model)"
        " VALUES ('k', 'web', 't', '{}', 'h', 'm')",
        "INSERT INTO chunks (document_id, ordinal, text, embedding)"
        " VALUES (999999, 0, 'x', array_fill(0.1, ARRAY[768])::vector)",
        "INSERT INTO chunks (document_id, ordinal, text, embedding)"
        " SELECT id, 0, 'x', array_fill(0.1, ARRAY[3])::vector FROM documents LIMIT 1",
    ],
)
def test_database_refuses_bad_rows(pg_sessions: sessionmaker[Session], bad_sql: str) -> None:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([note("a.md", "text")])
    with pytest.raises(Exception) as caught, pg_sessions.begin() as session:
        session.execute(text(bad_sql))
    assert isinstance(caught.value, IntegrityError) or "dimensions" in str(caught.value)


def test_migrations_go_down_and_up(pg_engine: Engine) -> None:
    name = scratch_database(Settings())
    migrate(name, "base", down=True)
    with pg_engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('chunks')")) is None
    migrate(name)
    with pg_engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('chunks')")) == "chunks"


def test_cli_ingest_and_stats(
    pg_sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("POSTGRES_DB", scratch_database(Settings()))
    monkeypatch.setenv("EMBEDDER", "fake")
    assert main(["ingest", "--no-arxiv", "--files", str(FILES)]) == 0
    out = capsys.readouterr().out
    assert "embedder: fake-bag-of-words; documents: 4" in out
    assert "skipped scan.pdf: no text layer" in out
    assert "new 4, updated 0, unchanged 0" in out
    assert main(["ingest", "--no-arxiv", "--files", str(FILES)]) == 0
    assert "new 0, updated 0, unchanged 4; chunks embedded: 0" in capsys.readouterr().out
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "documents: 4  file=4" in out and "embedded with fake-bag-of-words: 4" in out


def test_cli_without_a_gemini_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EMBEDDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert main(["ingest", "--no-arxiv", "--files", str(FILES)]) == 2
    assert "GEMINI_API_KEY is not set" in capsys.readouterr().err
