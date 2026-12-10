"""Retrieval on the real pgvector test database, with the offline fake embedder."""

from pathlib import Path

import pytest
from conftest import scratch_database
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.cli import main
from doc_assistant.config import Settings
from doc_assistant.documents import Document, Section
from doc_assistant.embeddings import FakeEmbedder
from doc_assistant.evaluation import Question, evaluate, first_hit_rank, load_questions, score
from doc_assistant.ingest import Ingestor
from doc_assistant.retrieval import Filters, Hit, Retriever, fuse, unique_documents

DOCS = [
    Document("arxiv:1", "arxiv", "Cardiology language models",
             (Section("Small models trained on heart clinic notes in many languages."),)),
    Document("arxiv:2", "arxiv", "Propaganda detection",
             (Section("A hybrid tool that flags propaganda in online news articles."),)),
    Document("arxiv:3", "arxiv", "Hyperbolic embeddings",
             (Section("Embedding layers in hyperbolic space instead of Euclidean space."),)),
    Document("file:notes.md", "file", "My notes",
             (Section("Propaganda posters from the 1940s, seen at the museum."),)),
]  # fmt: skip


def hit(chunk_id: int, key: str = "k") -> Hit:
    return Hit(chunk_id, key, "t", None, "x", 0.0)


# ---------- fusion and metrics: pure functions, no database ----------


def test_rrf_rewards_chunks_found_by_both_lists() -> None:
    fused = fuse({"vector": [hit(1), hit(2), hit(3)], "keyword": [hit(3), hit(4)]}, k=4)
    assert [h.chunk_id for h in fused] == [3, 1, 2, 4]  # 3 is in both lists
    assert fused[0].ranks == {"vector": 3, "keyword": 1}
    assert fused[0].score == pytest.approx(1 / 63 + 1 / 61)


def test_rrf_ignores_raw_scores() -> None:
    a = fuse({"v": [hit(1), hit(2)]}, k=2)
    huge = [Hit(1, "k", "t", None, "x", 1e9), Hit(2, "k", "t", None, "x", -5.0)]
    assert [h.chunk_id for h in fuse({"v": huge}, k=2)] == [h.chunk_id for h in a]


def test_unique_documents_keeps_rank_order() -> None:
    hits = [hit(1, "a"), hit(2, "b"), hit(3, "a"), hit(4, "c")]
    assert unique_documents(hits) == ["a", "b", "c"]


def test_metrics() -> None:
    q = Question("q", frozenset({"b"}))
    assert first_hit_rank(["a", "b"], q.relevant) == 2
    assert first_hit_rank(["a"], q.relevant) is None
    result = score("keyword", 5, [(q, 1), (q, 2), (q, None), (q, 7)])
    assert result.recall == pytest.approx(0.5)  # rank 7 is outside the top 5
    assert result.mrr == pytest.approx((1 + 0.5) / 4)
    assert len(result.misses) == 2


def test_question_file_errors(tmp_path: Path) -> None:
    bad = tmp_path / "q.jsonl"
    bad.write_text('{"question": "ok", "relevant": ["a"]}\n{"oops": 1}\n')
    with pytest.raises(ValueError, match="q.jsonl:2"):
        load_questions(bad)
    bad.write_text("\n")
    with pytest.raises(ValueError, match="no questions"):
        load_questions(bad)


def test_bundled_question_file_is_valid() -> None:
    questions = load_questions(Path(__file__).parents[1] / "eval/arxiv_questions.jsonl")
    assert len(questions) == 28
    assert all(key.startswith("arxiv:") for q in questions for key in q.relevant)


# ---------- searches on PostgreSQL ----------


@pytest.fixture
def retriever(pg_sessions: sessionmaker[Session]) -> Retriever:
    Ingestor(pg_sessions, FakeEmbedder()).ingest(DOCS)
    return Retriever(pg_sessions, FakeEmbedder())


@pytest.mark.postgres
def test_keyword_search_uses_stems_and_any_word(retriever: Retriever) -> None:
    # "detecting" ~ "detection" (stemming); "cats" matches nothing: OR keeps the rest.
    hits = retriever.search("detecting propaganda cats", 5, "keyword")
    assert unique_documents(hits)[0] == "arxiv:2"
    assert set(unique_documents(hits)) == {"arxiv:2", "file:notes.md"}


@pytest.mark.postgres
def test_keyword_title_words_weigh_more(retriever: Retriever) -> None:
    # "propaganda": a TITLE word in arxiv:2, only a body word in the notes.
    hits = retriever.search("propaganda", 5, "keyword")
    assert [h.document_key for h in hits] == ["arxiv:2", "file:notes.md"]


@pytest.mark.postgres
def test_keyword_search_with_only_stop_words_finds_nothing(retriever: Retriever) -> None:
    assert retriever.search("the and of", 5, "keyword") == []


@pytest.mark.postgres
def test_vector_search_returns_k_nearest_in_order(retriever: Retriever) -> None:
    hits = retriever.search("hyperbolic space embedding layers", 3, "vector")
    assert hits[0].document_key == "arxiv:3"
    assert len(hits) == 3
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


@pytest.mark.postgres
def test_filters_still_return_enough_rows(retriever: Retriever) -> None:
    only_arxiv = retriever.search("propaganda", 3, "vector", Filters(source="arxiv"))
    assert len(only_arxiv) == 3 and all(h.document_key.startswith("arxiv:") for h in only_arxiv)
    files = retriever.search("propaganda", 3, "hybrid", Filters(source="file"))
    assert [h.document_key for h in files] == ["file:notes.md"]
    chosen = retriever.search("models", 5, "vector", Filters(document_keys=["arxiv:1"]))
    assert {h.document_key for h in chosen} == {"arxiv:1"}


@pytest.mark.postgres
def test_hybrid_records_both_ranks(retriever: Retriever) -> None:
    [top, *_] = retriever.search("propaganda in news", 3, "hybrid")
    assert top.document_key == "arxiv:2"
    assert set(top.ranks) == {"vector", "keyword"}
    assert top.metadata == {}


@pytest.mark.postgres
@pytest.mark.parametrize(("question", "k"), [("  ", 5), ("ok", 0), ("ok", 51)])
def test_bad_search_input(retriever: Retriever, question: str, k: int) -> None:
    with pytest.raises(ValueError):
        retriever.search(question, k)


@pytest.mark.postgres
def test_evaluate_scores_every_mode(retriever: Retriever) -> None:
    questions = [
        Question("heart clinic notes", frozenset({"arxiv:1"})),
        Question("hyperbolic embeddings", frozenset({"arxiv:3"})),
    ]
    scores = {s.mode: s for s in evaluate(retriever, questions, k=1)}
    assert set(scores) == {"vector", "keyword", "hybrid"}
    assert scores["keyword"].recall == 1.0 and scores["keyword"].mrr == 1.0


@pytest.mark.postgres
def test_cli_search_and_eval(
    retriever: Retriever,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("POSTGRES_DB", scratch_database(Settings()))
    monkeypatch.setenv("EMBEDDER", "fake")
    assert main(["search", "propaganda news", "--k", "2"]) == 0
    out = capsys.readouterr().out
    assert "hybrid search with fake-bag-of-words: 2 chunks" in out
    assert "[1] Propaganda detection  (arxiv:2)" in out and "keyword#1" in out
    questions = tmp_path / "q.jsonl"
    questions.write_text('{"question": "propaganda news", "relevant": ["arxiv:2"]}\n')
    assert main(["eval", "--questions", str(questions), "--k", "1"]) == 0
    out = capsys.readouterr().out
    assert "1 questions, embedder fake-bag-of-words, top 1 documents" in out
    assert "keyword       100%   1.00" in out


@pytest.mark.postgres
def test_cli_ask_end_to_end_offline(
    retriever: Retriever, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("POSTGRES_DB", scratch_database(Settings()))
    monkeypatch.setenv("EMBEDDER", "fake")
    monkeypatch.setenv("LLM", "fake")
    assert main(["ask", "hyperbolic embedding layers", "--no-stream"]) == 0
    out = capsys.readouterr().out
    assert "Embedding layers in hyperbolic space instead of Euclidean space. [1]" in out
    assert "[1] Hyperbolic embeddings  arxiv:3" in out
    assert "(answered; fake-extractive;" in out
    monkeypatch.setenv("LLM", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert main(["ask", "anything"]) == 2
    assert "LLM=fake" in capsys.readouterr().err
