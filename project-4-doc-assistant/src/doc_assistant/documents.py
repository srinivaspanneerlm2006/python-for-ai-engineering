"""The data that flows through the pipeline. Plain frozen dataclasses: no I/O here.

    Document  one thing a user would call "a document": an arXiv paper, a PDF, a note
      └─ Section  a piece of it with a known place (a PDF page; one section for plain text)
    Chunk     a small, search-sized piece of one section: what gets embedded (M2)
              and what an answer cites (M4): "[2] report.pdf, page 3"

Why keep the page: an answer that says "see page 3" can be checked by a human.
Losing the page during chunking would make every citation vaguer.
"""

import hashlib
from dataclasses import dataclass, field
from typing import Literal

SourceKind = Literal["arxiv", "file"]


@dataclass(frozen=True)
class Section:
    text: str
    page: int | None = None  # 1-based PDF page; None for text without pages


@dataclass(frozen=True)
class Document:
    """`key` is stable and unique: re-loading the same paper/file gives the same key,
    so M2 can update it instead of storing a duplicate."""

    key: str  # "arxiv:2610.24894" or "file:notes/rag.md"
    source: SourceKind
    title: str
    sections: tuple[Section, ...]
    metadata: dict[str, str] = field(default_factory=dict)  # authors, url, published, ...

    @property
    def text(self) -> str:
        return "\n\n".join(section.text for section in self.sections)

    @property
    def content_hash(self) -> str:
        """Changes only when the text changes: M2 re-embeds only changed documents
        (embedding costs money and time; unchanged text needs no new vectors)."""
        return sha256(self.title + "\n" + self.text)


@dataclass(frozen=True)
class Chunk:
    document_key: str
    ordinal: int  # 0, 1, 2 ... within the document, in reading order
    text: str
    page: int | None

    @property
    def content_hash(self) -> str:
        return sha256(self.text)


@dataclass(frozen=True)
class Skipped:
    """A file we could not use, and why. Reported to the user, never silently dropped."""

    path: str
    reason: str


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
