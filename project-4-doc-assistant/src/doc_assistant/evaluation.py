"""Measure retrieval instead of guessing: "is hybrid really better?" becomes a number.

Each eval question lists the document(s) that answer it. For every question we look at
the DOCUMENTS (not chunks) in the top-k results:

  recall@k   share of questions whose answer is anywhere in the top k
             (M4 shows the top k to the LLM: an answer outside them cannot be used)
  MRR        mean reciprocal rank: 1/rank of the first right document, 0 if missing.
             1.0 = always first; 0.5 = usually second. Rewards ranking it HIGH.

eval/arxiv_questions.jsonl was written by reading the abstracts, so it is a sanity
check, not a neutral benchmark: questions reuse some words of the papers they target.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from doc_assistant.retrieval import MODES, Filters, Mode, Retriever, unique_documents


@dataclass(frozen=True)
class Question:
    question: str
    relevant: frozenset[str]


@dataclass(frozen=True)
class Score:
    mode: Mode
    k: int
    recall: float
    mrr: float
    misses: tuple[str, ...]  # questions whose answer was not in the top k


def load_questions(path: Path) -> list[Question]:
    questions = []
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            questions.append(Question(item["question"], frozenset(item["relevant"])))
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"{path}:{number}: bad question line ({error})") from error
    if not questions:
        raise ValueError(f"{path}: no questions")
    return questions


def first_hit_rank(ranked_documents: Sequence[str], relevant: frozenset[str]) -> int | None:
    for rank, key in enumerate(ranked_documents, start=1):
        if key in relevant:
            return rank
    return None


def score(mode: Mode, k: int, ranks: Sequence[tuple[Question, int | None]]) -> Score:
    found = [rank for _, rank in ranks if rank is not None and rank <= k]
    return Score(
        mode=mode,
        k=k,
        recall=len(found) / len(ranks),
        mrr=sum(1 / rank for rank in found) / len(ranks),
        misses=tuple(q.question for q, rank in ranks if rank is None or rank > k),
    )


def evaluate(
    retriever: Retriever,
    questions: Sequence[Question],
    k: int = 5,
    modes: Sequence[Mode] = MODES,
    filters: Filters | None = None,
) -> list[Score]:
    scores = []
    for mode in modes:
        ranks = []
        for question in questions:
            # Ask for extra chunks: several chunks may belong to the same document.
            hits = retriever.search(question.question, k=min(50, k * 3), mode=mode, filters=filters)
            documents = unique_documents(hits)[:k]
            ranks.append((question, first_hit_rank(documents, question.relevant)))
        scores.append(score(mode, k, ranks))
    return scores
