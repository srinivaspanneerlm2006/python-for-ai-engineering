"""Command line.

    doc-assistant inspect [--files DIR] [--no-arxiv] [--show N]   load + chunk only (M1)
    doc-assistant ingest  [--files DIR] [--no-arxiv]              embed + store in pgvector (M2)
    doc-assistant stats                                           what the database holds
    doc-assistant search "question" [--mode hybrid|vector|keyword] [--k 5] [--source arxiv]
    doc-assistant eval [--k 5]       recall@k and MRR of each search mode (M3)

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

from google import genai
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.chunking import ChunkSettings, chunk_document
from doc_assistant.config import Settings
from doc_assistant.db import make_engine
from doc_assistant.documents import Chunk
from doc_assistant.embeddings import Embedder, EmbeddingError, FakeEmbedder, GeminiEmbedder
from doc_assistant.evaluation import evaluate, load_questions
from doc_assistant.ingest import Ingestor, Outcome, stats
from doc_assistant.loaders import LoadResult, load_arxiv, load_files
from doc_assistant.retrieval import MODES, Filters, Hit, Retriever

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_ARXIV_DB = PROJECT.parent / "project-2-web-scraper/data/scraper.db"
DEFAULT_QUESTIONS = PROJECT / "eval/arxiv_questions.jsonl"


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
        chunking = ChunkSettings(args.max_chars, args.overlap)
        result = load(args)
        if args.command == "inspect":
            return inspect(result, chunking, args.show)
        return ingest(result, chunking, Settings())
    except (ValueError, OSError, RuntimeError, EmbeddingError) as error:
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

    engine = make_engine(settings.database_url())
    try:
        sessions = sessionmaker(engine, expire_on_commit=False)
        report = Ingestor(sessions, embedder, chunking).ingest(result.documents, progress)
    finally:
        engine.dispose()
    print(report.summary())
    return 0


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedder == "fake":
        return FakeEmbedder()
    if settings.gemini_api_key is None:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Put it in .env, or try offline with EMBEDDER=fake."
        )
    client = genai.Client(api_key=settings.gemini_api_key.get_secret_value())
    return GeminiEmbedder(client, settings.embedding_model, settings.embed_batch_size)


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
