"""Load documents from two places, into one shape (Document).

  arXiv papers   Project 2's SQLite database (records with source = 'arxiv'), opened
                 READ-ONLY: this project never changes Project 2's data.
  your files     a folder of .pdf / .md / .txt files (searched recursively)

A file that cannot be used is reported as Skipped with a reason, never silently dropped:
  encrypted PDF, a PDF with no text layer (a scan: would need OCR), not UTF-8, too big,
  empty after cleaning.
"""

import json
import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from doc_assistant.cleaning import clean_text
from doc_assistant.documents import Document, Section, Skipped

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
SUFFIXES = TEXT_SUFFIXES | {".pdf"}
MAX_FILE_BYTES = 20 * 1024 * 1024  # 20 MB: bigger files are probably not notes/papers

logging.getLogger("pypdf").setLevel(logging.ERROR)  # pypdf warns loudly about odd-but-readable PDFs


@dataclass
class LoadResult:
    documents: list[Document] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)

    def extend(self, other: LoadResult) -> None:
        self.documents.extend(other.documents)
        self.skipped.extend(other.skipped)


# ---------- arXiv papers from Project 2 ----------


def load_arxiv(db_path: Path) -> LoadResult:
    """Every arXiv paper Project 2 saved: title + abstract, with authors and links."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Project 2 database not found: {db_path}")
    result = LoadResult()
    # mode=ro: SQLite itself refuses any write, even by mistake.
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        rows = conn.execute(
            "SELECT key, data FROM records WHERE source = 'arxiv' ORDER BY key"
        ).fetchall()
    for key, data in rows:
        try:
            result.documents.append(arxiv_document(json.loads(data)))
        except (KeyError, TypeError, ValueError) as error:
            result.skipped.append(Skipped(f"arxiv:{key}", f"unexpected record format ({error})"))
    return result


def arxiv_document(paper: dict[str, object]) -> Document:
    summary = clean_text(str(paper["summary"]))
    if not summary:
        raise ValueError("empty abstract")
    authors = paper.get("authors") or []
    return Document(
        key=f"arxiv:{paper['arxiv_id']}",
        source="arxiv",
        title=clean_text(str(paper["title"])),
        sections=(Section(summary),),
        metadata={
            "authors": ", ".join(str(a) for a in authors) if isinstance(authors, list) else "",
            "published": str(paper.get("published", ""))[:10],
            "url": str(paper.get("abs_url", "")),
            "category": str(paper.get("primary_category", "")),
        },
    )


# ---------- your own files ----------


def load_files(folder: Path) -> LoadResult:
    if not folder.is_dir():
        raise NotADirectoryError(f"Not a folder: {folder}")
    result = LoadResult()
    for path in _candidate_files(folder):
        relative = path.relative_to(folder).as_posix()
        try:
            result.documents.append(load_file(path, relative))
        except UnusableFile as problem:
            result.skipped.append(Skipped(relative, str(problem)))
    return result


def _candidate_files(folder: Path) -> Iterator[Path]:
    """Supported files in a stable order; hidden files/folders (.git, .venv) are ignored."""
    for path in sorted(folder.rglob("*")):
        parts = path.relative_to(folder).parts
        if any(part.startswith(".") for part in parts):
            continue
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in SUFFIXES:
            yield path


class UnusableFile(Exception):
    pass


def load_file(path: Path, relative: str) -> Document:
    if path.stat().st_size > MAX_FILE_BYTES:
        raise UnusableFile(f"larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
    if path.suffix.lower() == ".pdf":
        sections, title = _pdf_sections(path)
    else:
        sections, title = _text_sections(path)
    if not sections:
        raise UnusableFile("no text left after cleaning")
    return Document(
        key=f"file:{relative}",
        source="file",
        title=title or path.stem,
        sections=tuple(sections),
        metadata={"path": relative, "pages": str(len(sections)) if sections[0].page else ""},
    )


def _text_sections(path: Path) -> tuple[list[Section], str]:
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise UnusableFile("not UTF-8 text") from error
    text = clean_text(raw)
    title = ""
    if path.suffix.lower() in {".md", ".markdown"}:
        for line in raw.splitlines():
            if line.startswith("# "):  # the first top-level heading is the title
                title = clean_text(line[2:])
                break
    return ([Section(text)] if text else []), title


def _pdf_sections(path: Path) -> tuple[list[Section], str]:
    """One Section per page that has text, so chunks can cite their page."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise UnusableFile("encrypted PDF (password protected)")
        pages = [(number, clean_text(page.extract_text() or ""))
                 for number, page in enumerate(reader.pages, start=1)]  # fmt: skip
        title = (reader.metadata.title if reader.metadata else None) or ""
    except PdfReadError as error:
        raise UnusableFile(f"broken PDF ({error})") from error
    sections = [Section(text, page) for page, text in pages if text]
    if pages and not sections:
        raise UnusableFile("no text layer: probably a scan (would need OCR)")
    return sections, clean_text(title)
