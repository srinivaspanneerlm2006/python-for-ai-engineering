"""Command line.

    doc-assistant inspect                     arXiv papers from Project 2 (default path)
    doc-assistant inspect --files ~/notes     your own .pdf/.md/.txt files too
    doc-assistant inspect --no-arxiv --files ~/notes --show 3   print the first 3 chunks

M1 only loads and chunks (no network, no database): you see exactly what would be
embedded in M2, and what was skipped and why.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from doc_assistant.chunking import ChunkSettings, chunk_document
from doc_assistant.documents import Chunk
from doc_assistant.loaders import LoadResult, load_arxiv, load_files

DEFAULT_ARXIV_DB = Path(__file__).resolve().parents[3] / "project-2-web-scraper/data/scraper.db"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="doc-assistant", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="load + chunk documents and show statistics")
    inspect.add_argument("--arxiv-db", type=Path, default=DEFAULT_ARXIV_DB,
                         help="Project 2 SQLite database (read-only)")  # fmt: skip
    inspect.add_argument("--no-arxiv", action="store_true", help="skip the arXiv papers")
    inspect.add_argument("--files", type=Path, help="a folder of .pdf / .md / .txt files")
    inspect.add_argument("--max-chars", type=int, default=ChunkSettings.max_chars)
    inspect.add_argument("--overlap", type=int, default=ChunkSettings.overlap_chars)
    inspect.add_argument(
        "--show", type=int, default=0, metavar="N", help="print the first N chunks"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = ChunkSettings(args.max_chars, args.overlap)
        result = LoadResult()
        if not args.no_arxiv:
            result.extend(load_arxiv(args.arxiv_db))
        if args.files:
            result.extend(load_files(args.files.expanduser()))
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    chunks = [chunk for doc in result.documents for chunk in chunk_document(doc, settings)]
    print(report(result, chunks))
    for chunk in chunks[: args.show]:
        print(show_chunk(chunk))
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
