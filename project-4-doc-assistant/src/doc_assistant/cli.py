"""Command line.

    doc-assistant inspect [--files DIR] [--no-arxiv] [--show N]   load + chunk only (M1)
    doc-assistant ingest  [--files DIR] [--no-arxiv]              embed + store in pgvector (M2)
    doc-assistant stats                                           what the database holds
    doc-assistant search "question" [--mode hybrid|vector|keyword] [--k 5] [--source arxiv]
    doc-assistant eval [--k 5]       recall@k and MRR of each search mode (M3)
    doc-assistant ask "question" [--source arxiv] [--no-stream]   answer with sources (M4)
    doc-assistant serve [--port 8000]   web page + HTTP API on 127.0.0.1 (M5)
    doc-assistant eval-answers [--yes]  answer quality on eval/answer_questions.jsonl (M6)
    doc-assistant usage [--days 30]     tokens (and cost, if prices are set) per day (M6)

`inspect` needs no network and no database: it shows exactly what `ingest` would embed,
and what was skipped and why. `ingest` is safe to repeat: unchanged documents are skipped
without calling the embedding API.
"""

import argparse
import logging
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.answer import Answer, Assistant
from doc_assistant.answer_eval import CaseResult, evaluate_answers, load_cases, summarize
from doc_assistant.chunking import ChunkSettings, chunk_document
from doc_assistant.config import Settings
from doc_assistant.db import make_engine
from doc_assistant.documents import Chunk
from doc_assistant.embeddings import EmbeddingError
from doc_assistant.evaluation import evaluate, load_questions
from doc_assistant.ingest import Ingestor, Outcome, stats
from doc_assistant.llm import LLMError
from doc_assistant.loaders import LoadResult, load_arxiv, load_files
from doc_assistant.retrieval import MODES, Filters, Hit, Retriever
from doc_assistant.services import build_embedder, build_llm
from doc_assistant.usage import Prices, metered, usage_report

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_ARXIV_DB = PROJECT.parent / "project-2-web-scraper/data/scraper.db"
DEFAULT_QUESTIONS = PROJECT / "eval/arxiv_questions.jsonl"
DEFAULT_ANSWER_CASES = PROJECT / "eval" / "answer_questions.jsonl"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="doc-assistant", description="Document assistant")
    commands = parser.add_subparsers(dest="command", required=True)

    inspect = commands.add_parser("inspect", help="load + chunk documents and show statistics")
    add_source_arguments(inspect)
    inspect.add_argument(
        "--show", type=int, default=0, metavar="N", help="print the first N chunks"
    )

    ingest = commands.add_parser("ingest", help="embed documents and store them in PostgreSQL")
    add_source_arguments(ingest)

    commands.add_parser("stats", help="documents and chunks in the database")

    search = commands.add_parser("search", help="find the chunks that best match a question")
    search.add_argument("question")
    search.add_argument("--mode", choices=MODES, default="hybrid")
    search.add_argument("--k", type=int, default=5)
    search.add_argument("--source", choices=["arxiv", "file"])

    evaluation = commands.add_parser("eval", help="recall@k and MRR of each search mode")
    evaluation.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    evaluation.add_argument("--k", type=int, default=5)
    evaluation.add_argument("--misses", action="store_true", help="list the missed questions")

    ask = commands.add_parser("ask", help="answer a question from the documents, with sources")
    ask.add_argument("question")
    ask.add_argument("--source", choices=["arxiv", "file"])
    ask.add_argument("--no-stream", action="store_true", help="print the answer only when done")

    answers = commands.add_parser("eval-answers", help="measure answer quality")
    answers.add_argument("--questions", type=Path, default=DEFAULT_ANSWER_CASES)
    answers.add_argument(
        "--yes", action="store_true", help="really call Gemini (one answer per case: costs money)"
    )
    answers.add_argument("--failures", action="store_true", help="show the failed cases")

    usage = commands.add_parser("usage", help="model calls, tokens and cost per day")
    usage.add_argument("--days", type=int, default=30)

    serve = commands.add_parser("serve", help="run the web page and HTTP API")
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="127.0.0.1 = this computer only (default); 0.0.0.0 = whole network",
    )
    serve.add_argument("--port", type=int, default=8000)
    return parser


def add_source_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("--arxiv-db", type=Path, default=DEFAULT_ARXIV_DB,
                         help="Project 2 SQLite database (read-only)")  # fmt: skip
    command.add_argument("--no-arxiv", action="store_true", help="skip the arXiv papers")
    command.add_argument("--files", type=Path, help="a folder of .pdf / .md / .txt files")
    command.add_argument("--max-chars", type=int, default=ChunkSettings.max_chars)
    command.add_argument("--overlap", type=int, default=ChunkSettings.overlap_chars)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "stats":
            return show_stats(Settings())
        if args.command == "search":
            return search(args, Settings())
        if args.command == "eval":
            return run_eval(args, Settings())
        if args.command == "ask":
            return ask(args, Settings())
        if args.command == "eval-answers":
            return run_answer_eval(args, Settings())
        if args.command == "usage":
            return show_usage(args, Settings())
        if args.command == "serve":
            return serve(args, Settings())
        chunking = ChunkSettings(args.max_chars, args.overlap)
        result = load(args)
        if args.command == "inspect":
            return inspect(result, chunking, args.show)
        return ingest(result, chunking, Settings())
    except (ValueError, OSError, RuntimeError, EmbeddingError, LLMError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except OperationalError:
        print(
            "error: cannot reach PostgreSQL. Start it with: docker compose up -d", file=sys.stderr
        )
        return 2


def load(args: argparse.Namespace) -> LoadResult:
    result = LoadResult()
    if not args.no_arxiv:
        result.extend(load_arxiv(args.arxiv_db))
    if args.files:
        result.extend(load_files(args.files.expanduser()))
    return result


def inspect(result: LoadResult, chunking: ChunkSettings, show: int) -> int:
    chunks = [chunk for doc in result.documents for chunk in chunk_document(doc, chunking)]
    print(report(result, chunks))
    for chunk in chunks[:show]:
        print(show_chunk(chunk))
    return 0


def ingest(result: LoadResult, chunking: ChunkSettings, settings: Settings) -> int:
    embedder = build_embedder(settings)  # first: a missing key fails before any DB work
    print(f"embedder: {embedder.model}; documents: {len(result.documents)}")
    for item in result.skipped:
        print(f"  skipped {item.path}: {item.reason}")

    def progress(key: str, outcome: Outcome) -> None:
        if outcome != "unchanged":
            print(f"  {outcome:<9} {key}")

    with database(settings) as sessions:
        embedder, _ = metered(embedder, None, sessions)
        report = Ingestor(sessions, embedder, chunking).ingest(result.documents, progress)
    print(report.summary())
    return 0


def ask(args: argparse.Namespace, settings: Settings) -> int:
    embedder, llm = build_embedder(settings), build_llm(settings)
    stream = not args.no_stream

    def show(piece: str) -> None:
        print(piece, end="", flush=True)

    with database(settings) as sessions:
        embedder, metered_llm = metered(embedder, llm, sessions)
        assert metered_llm is not None
        assistant = Assistant(Retriever(sessions, embedder), metered_llm, settings.answer_k)
        answer = assistant.ask(args.question, Filters(source=args.source), show if stream else None)
    if stream and answer.sources and answer.status != "not_found":
        print("\n")  # the streamed text is already on screen; below: the checked result
    print(show_answer(answer, include_text=not stream or answer.status == "not_found"))
    return 0 if answer.status == "answered" else 1


def serve(args: argparse.Namespace, settings: Settings) -> int:
    import uvicorn  # only needed here: keeps the other commands fast to start

    if args.host != "127.0.0.1" and settings.api_token is None:
        print("warning: no API_TOKEN set, so anyone on the network can ask (using your Gemini "
              "quota), upload and delete. Set API_TOKEN in .env.", file=sys.stderr)  # fmt: skip
    uvicorn.run("doc_assistant.api.app:create_app", factory=True, host=args.host,
                port=args.port)  # fmt: skip
    return 0


def show_answer(answer: Answer, include_text: bool = True) -> str:
    lines = [answer.text, ""] if include_text else []
    if answer.citations:
        lines.append("Sources:")
        for c in answer.citations:
            page = f", page {c.page}" if c.page else ""
            lines.append(f"  [{c.number}] {c.title}{page}  {c.url or c.document_key}")
    lines += [f"warning: {w}" for w in answer.warnings]
    if answer.model:
        lines.append(f"({answer.status}; {answer.model}; tokens in {answer.input_tokens}, "
                     f"out {answer.output_tokens})")  # fmt: skip
    return "\n".join(lines).strip()


@contextmanager
def database(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = make_engine(settings.database_url())
    try:
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()


def search(args: argparse.Namespace, settings: Settings) -> int:
    embedder = build_embedder(settings)
    with database(settings) as sessions:
        embedder, _ = metered(embedder, None, sessions)
        hits = Retriever(sessions, embedder).search(
            args.question, args.k, args.mode, Filters(source=args.source)
        )
    print(f"{args.mode} search with {embedder.model}: {len(hits)} chunks")
    for number, hit in enumerate(hits, start=1):
        print(show_hit(number, hit))
    return 0


def show_hit(number: int, hit: Hit) -> str:
    where = f", page {hit.page}" if hit.page else ""
    ranks = " ".join(f"{name}#{rank}" for name, rank in hit.ranks.items())
    preview = hit.text if len(hit.text) <= 240 else hit.text[:237] + "..."
    return (f"\n[{number}] {hit.title}  ({hit.document_key}{where})\n"
            f"    score {hit.score:.4f}  {ranks}\n    {preview}")  # fmt: skip


def run_eval(args: argparse.Namespace, settings: Settings) -> int:
    questions = load_questions(args.questions)
    embedder = build_embedder(settings)
    with database(settings) as sessions:
        embedder, _ = metered(embedder, None, sessions)
        scores = evaluate(Retriever(sessions, embedder), questions, args.k)
    print(f"{len(questions)} questions, embedder {embedder.model}, top {args.k} documents")
    print(f"{'mode':<8} {'recall@' + str(args.k):>9} {'MRR':>6}")
    for result in scores:
        print(f"{result.mode:<8} {result.recall:>9.0%} {result.mrr:>6.2f}")
    if args.misses:
        for result in scores:
            for question in result.misses:
                print(f"  {result.mode} missed: {question}")
    return 0


def run_answer_eval(args: argparse.Namespace, settings: Settings) -> int:
    cases = load_cases(args.questions)
    if settings.llm == "gemini" and not args.yes:
        print(f"This asks Gemini {len(cases)} questions (model {settings.generation_model}),"
              " which costs money. Run again with --yes, or offline with LLM=fake.")  # fmt: skip
        return 2
    embedder, llm = build_embedder(settings), build_llm(settings)

    def progress(result: CaseResult) -> None:
        mark = "ok  " if result.passed else "FAIL"
        print(f"  {mark} {result.answer.status:<11} {result.case.question[:70]}", flush=True)

    with database(settings) as sessions:
        embedder, metered_llm = metered(embedder, llm, sessions)
        assert metered_llm is not None
        assistant = Assistant(Retriever(sessions, embedder), metered_llm, settings.answer_k)
        results = evaluate_answers(assistant, cases, progress)
    s = summarize(results)
    print(f"\n{s.cases} cases, LLM {llm.model}, embedder {embedder.model}")
    print(f"answerable ({s.answerable}): answered {s.answered:.0%}, "
          f"right source {s.right_source:.0%}, facts {s.facts:.0%}")  # fmt: skip
    print(f"unanswerable ({s.unanswerable}): refused {s.refused:.0%}")
    print(f"tokens: {s.input_tokens} in, {s.output_tokens} out")
    if args.failures:
        for result in results:
            if not result.passed:
                print(f"\n- {result.case.question}\n  [{result.answer.status}] "
                      f"{result.answer.text[:300]}")  # fmt: skip
    return 0


def show_usage(args: argparse.Namespace, settings: Settings) -> int:
    prices = Prices(settings.price_input_per_million, settings.price_output_per_million,
                    settings.price_embedding_per_million)  # fmt: skip
    with database(settings) as sessions:
        lines = usage_report(sessions, args.days, prices)
    if not lines:
        print(f"No model calls in the last {args.days} days.")
        return 0
    print(f"{'day':<10} {'operation':<15} {'model':<22} {'calls':>5} {'items':>6} "
          f"{'tokens in':>10} {'out':>8} {'cost $':>9}")  # fmt: skip
    total, complete = 0.0, True
    for line in lines:
        cost = "?" if line.cost is None else f"{line.cost:.4f}"
        total += line.cost or 0.0
        complete = complete and line.cost is not None
        tokens_in = f"{line.input_tokens}" + ("*" if line.calls_without_tokens else "")
        print(f"{line.day.isoformat():<10} {line.operation:<15} {line.model[:22]:<22} "
              f"{line.calls:>5} {line.items:>6} {tokens_in:>10} {line.output_tokens:>8} "
              f"{cost:>9}")  # fmt: skip
    print(f"total cost: ${total:.4f}" + ("" if complete else " (incomplete: see ? and *)"))
    if not complete:
        print("? = no price set (PRICE_*_PER_MILLION in .env) or tokens not reported; "
              "* = some calls had no token count")  # fmt: skip
    return 0


def show_stats(settings: Settings) -> int:
    engine = make_engine(settings.database_url())
    try:
        result = stats(sessionmaker(engine))
    finally:
        engine.dispose()
    docs = "  ".join(f"{source}={count}" for source, count in sorted(result.documents.items()))
    print(f"documents: {sum(result.documents.values())}  {docs}".rstrip())
    print(f"chunks:    {result.chunks}")
    for model, count in sorted(result.models.items()):
        print(f"  embedded with {model}: {count} documents")
    return 0


def report(result: LoadResult, chunks: list[Chunk]) -> str:
    by_source = Counter(doc.source for doc in result.documents)
    sizes = sorted(len(chunk.text) for chunk in chunks)
    lines = [
        f"documents: {len(result.documents)}  "
        + "  ".join(f"{source}={count}" for source, count in sorted(by_source.items())),
        f"chunks:    {len(chunks)}",
    ]
    if sizes:
        lines.append(f"chunk size (chars): min {sizes[0]}, median {sizes[len(sizes) // 2]}, "
                     f"max {sizes[-1]}   (~{sum(sizes) // 4:,} tokens in total)")  # fmt: skip
    if result.skipped:
        lines.append(f"skipped:   {len(result.skipped)}")
        lines += [f"  - {item.path}: {item.reason}" for item in result.skipped]
    return "\n".join(lines)


def show_chunk(chunk: Chunk) -> str:
    where = f", page {chunk.page}" if chunk.page else ""
    header = f"--- {chunk.document_key} #{chunk.ordinal}{where} ({len(chunk.text)} chars)"
    return f"\n{header}\n{chunk.text}"
