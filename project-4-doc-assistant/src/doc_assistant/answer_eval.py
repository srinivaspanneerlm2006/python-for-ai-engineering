"""Measure ANSWERS, not just retrieval: does the assistant answer when it can, cite the
right paper, state the facts, and refuse when the documents do not know?

eval/answer_questions.jsonl, one case per line:
    {"question": "...", "relevant": ["arxiv:2610.40518"], "expect": [["4,462", "4462"]]}
    {"question": "What is the capital of Australia?", "relevant": [], "expect": []}

`expect` is a list of facts; each fact lists the spellings that count ("4,462" or "4462").
`relevant: []` marks a question the documents CANNOT answer: the right result is a refusal.

Scores (each a share of the cases it applies to):
  answered      answerable cases with status "answered" (checked citations)
  right source  answerable cases citing at least one relevant document
  facts         expected facts found in the answer text (case-insensitive)
  refused       unanswerable cases answered with "not in the documents"

Honest limits: "facts" checks that the words appear, not that the sentence around them
is right, and the expected facts come from the abstracts we wrote the questions from.
A model-graded check (faithfulness: is every sentence supported by its cited source?)
would catch more, at the price of another model call per case.
"""

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from doc_assistant.answer import Answer, Assistant


@dataclass(frozen=True)
class Case:
    question: str
    relevant: frozenset[str]
    expect: tuple[tuple[str, ...], ...]

    @property
    def answerable(self) -> bool:
        return bool(self.relevant)


@dataclass(frozen=True)
class CaseResult:
    case: Case
    answer: Answer
    cites_relevant: bool
    facts_found: int

    @property
    def passed(self) -> bool:
        if not self.case.answerable:
            return self.answer.status == "not_found"
        return (self.answer.status == "answered" and self.cites_relevant
                and self.facts_found == len(self.case.expect))  # fmt: skip


@dataclass(frozen=True)
class Summary:
    cases: int
    answerable: int
    answered: float
    right_source: float
    facts: float
    unanswerable: int
    refused: float
    input_tokens: int
    output_tokens: int


def load_cases(path: Path) -> list[Case]:
    cases = []
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            expect = tuple(tuple(str(s) for s in fact) for fact in item["expect"])
            case = Case(item["question"], frozenset(item["relevant"]), expect)
            if any(not fact for fact in expect) or (expect and not case.relevant):
                raise ValueError("facts need spellings, and only answerable cases have facts")
            cases.append(case)
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"{path}:{number}: bad case ({error})") from error
    if not cases:
        raise ValueError(f"{path}: no cases")
    return cases


def judge(case: Case, answer: Answer) -> CaseResult:
    text = answer.text.lower()
    found = sum(any(s.lower() in text for s in fact) for fact in case.expect)
    cited = {c.document_key for c in answer.citations}
    return CaseResult(case, answer, bool(cited & case.relevant), found)


def evaluate_answers(
    assistant: Assistant, cases: Sequence[Case],
    progress: Callable[[CaseResult], None] | None = None,
) -> list[CaseResult]:  # fmt: skip
    results = []
    for case in cases:
        result = judge(case, assistant.ask(case.question))
        results.append(result)
        if progress:
            progress(result)
    return results


def summarize(results: Sequence[CaseResult]) -> Summary:
    answerable = [r for r in results if r.case.answerable]
    others = [r for r in results if not r.case.answerable]
    facts_total = sum(len(r.case.expect) for r in answerable)
    return Summary(
        cases=len(results),
        answerable=len(answerable),
        answered=_share(r.answer.status == "answered" for r in answerable),
        right_source=_share(r.cites_relevant for r in answerable),
        facts=sum(r.facts_found for r in answerable) / facts_total if facts_total else 0.0,
        unanswerable=len(others),
        refused=_share(r.answer.status == "not_found" for r in others),
        input_tokens=sum(r.answer.input_tokens for r in results),
        output_tokens=sum(r.answer.output_tokens for r in results),
    )


def _share(flags: Iterable[bool]) -> float:
    values = list(flags)
    return sum(values) / len(values) if values else 0.0
