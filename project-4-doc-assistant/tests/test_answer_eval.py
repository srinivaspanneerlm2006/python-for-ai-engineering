"""Answer evaluation: judging, scoring, the case file and the cost guard."""

from pathlib import Path

import pytest
from conftest import scratch_database
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.answer import Answer, Citation
from doc_assistant.answer_eval import Case, judge, load_cases, summarize
from doc_assistant.cli import main
from doc_assistant.config import Settings
from doc_assistant.documents import Document, Section
from doc_assistant.embeddings import FakeEmbedder
from doc_assistant.ingest import Ingestor

PAPER = Case("How many pairs?", frozenset({"arxiv:1"}), (("4,462", "4462"), ("GPT-4o",)))
TRAP = Case("Capital of Australia?", frozenset(), ())


def answer(status: str, text: str, *keys: str, tokens: int = 0) -> Answer:
    citations = [Citation(n, k, "t", None, "") for n, k in enumerate(keys, start=1)]
    return Answer("q", status, text, citations, input_tokens=tokens)  # type: ignore[arg-type]


def test_a_full_pass_needs_status_source_and_every_fact() -> None:
    good = judge(PAPER, answer("answered", "It has 4462 pairs made with gpt-4o [1].", "arxiv:1"))
    assert good.passed and good.facts_found == 2 and good.cites_relevant
    wrong_paper = judge(PAPER, answer("answered", "4,462 pairs, GPT-4o [1].", "arxiv:9"))
    assert not wrong_paper.passed and not wrong_paper.cites_relevant
    missing_fact = judge(PAPER, answer("answered", "4,462 pairs [1].", "arxiv:1"))
    assert not missing_fact.passed and missing_fact.facts_found == 1
    unchecked = judge(PAPER, answer("unsupported", "4,462 pairs by GPT-4o."))
    assert not unchecked.passed


def test_unanswerable_passes_only_by_refusing() -> None:
    assert judge(TRAP, answer("not_found", "The documents do not contain the answer.")).passed
    assert not judge(TRAP, answer("answered", "Canberra [1].", "arxiv:1")).passed


def test_summary_shares() -> None:
    results = [
        judge(PAPER, answer("answered", "4462 by GPT-4o [1]", "arxiv:1", tokens=100)),
        judge(PAPER, answer("answered", "4462 [1]", "arxiv:2", tokens=100)),
        judge(TRAP, answer("not_found", "")),
        judge(TRAP, answer("answered", "Canberra [1]", "arxiv:1")),
    ]
    s = summarize(results)
    assert (s.cases, s.answerable, s.unanswerable) == (4, 2, 2)
    assert (s.answered, s.right_source, s.facts, s.refused) == (1.0, 0.5, 0.75, 0.5)
    assert s.input_tokens == 200


def test_case_file_errors(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    for bad in ['{"question": "q", "relevant": [], "expect": [["x"]]}',  # facts but unanswerable
                '{"question": "q", "relevant": ["a"], "expect": [[]]}',  # a fact with no spelling
                '{"question": "q"}']:  # fmt: skip
        path.write_text(bad + "\n")
        with pytest.raises(ValueError, match="cases.jsonl:1"):
            load_cases(path)


def test_bundled_cases_are_valid() -> None:
    cases = load_cases(Path(__file__).parents[1] / "eval" / "answer_questions.jsonl")
    assert len(cases) == 19
    assert sum(c.answerable for c in cases) == 13


def test_gemini_eval_needs_yes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "not-used")
    assert main(["eval-answers"]) == 2  # stops before building any client
    assert "costs money" in capsys.readouterr().out


@pytest.mark.postgres
def test_cli_eval_answers_offline(
    pg_sessions: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], tmp_path: Path,
) -> None:  # fmt: skip
    paper = Document("arxiv:1", "arxiv", "IndicIPR-QA",
                     (Section("The dataset contains 4,462 QA pairs. More text."),))  # fmt: skip
    Ingestor(pg_sessions, FakeEmbedder()).ingest([paper])
    cases = tmp_path / "cases.jsonl"
    cases.write_text('{"question": "how many QA pairs", "relevant": ["arxiv:1"], '
                     '"expect": [["4,462"]]}\n')  # fmt: skip
    for name, value in {"POSTGRES_DB": scratch_database(Settings()), "EMBEDDER": "fake",
                        "LLM": "fake"}.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    assert main(["eval-answers", "--questions", str(cases)]) == 0
    out = capsys.readouterr().out
    assert "ok   answered" in out
    assert "answerable (1): answered 100%, right source 100%, facts 100%" in out
