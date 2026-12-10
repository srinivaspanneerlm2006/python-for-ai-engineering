"""Split documents into chunks: the pieces that get embedded, retrieved and cited.

Why chunk at all?
  * An embedding is ONE vector for a whole text. A 30-page PDF squeezed into one vector
    blurs every topic together; a question about page 12 would not find it.
  * The LLM prompt (M4) should hold only the few relevant pieces, not whole books:
    cheaper, faster, and less to get distracted by.

How (a "recursive" splitter, the common default):
  1. split a section into paragraphs; pack whole paragraphs into a chunk up to max_chars
  2. a paragraph that is too long alone is split into sentences; a sentence that is
     still too long is split at word boundaries (never in the middle of a word)
  3. OVERLAP: each new chunk starts with the last ~overlap_chars of the previous one,
     so a fact that sits on a boundary appears whole in at least one chunk
  4. chunks never cross sections (PDF pages), so every chunk has exactly one page
     for its citation. Trade-off: a sentence that runs across a page break is cut.

Sizes are in characters (about 4 characters per English token). The defaults
(1200 / 200) keep a typical arXiv abstract in one chunk.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from doc_assistant.documents import Chunk, Document

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


@dataclass(frozen=True)
class ChunkSettings:
    max_chars: int = 1200
    overlap_chars: int = 200

    def __post_init__(self) -> None:
        if self.max_chars < 100:
            raise ValueError("max_chars must be at least 100")
        if not 0 <= self.overlap_chars < self.max_chars // 2:
            raise ValueError("overlap_chars must be >= 0 and less than half of max_chars")


def chunk_document(document: Document, settings: ChunkSettings | None = None) -> list[Chunk]:
    settings = settings or ChunkSettings()
    chunks: list[Chunk] = []
    for section in document.sections:
        for text in split_text(section.text, settings):
            chunks.append(Chunk(document.key, len(chunks), text, section.page))
    return chunks


def split_text(text: str, settings: ChunkSettings) -> list[str]:
    pieces = list(_pieces(text, settings.max_chars))
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        joined = f"{current}\n\n{piece}" if current else piece
        if len(joined) <= settings.max_chars:
            current = joined
            continue
        chunks.append(current)
        tail = _tail(current, settings.overlap_chars)
        # The overlap must never push a chunk over max_chars: drop it if it would.
        current = (
            f"{tail} {piece}"
            if tail and len(tail) + 1 + len(piece) <= settings.max_chars
            else piece
        )
    if current:
        chunks.append(current)
    return chunks


def _pieces(text: str, max_chars: int) -> Iterator[str]:
    """Paragraphs, or smaller parts of paragraphs that are too long: each <= max_chars."""
    for paragraph in text.split("\n\n"):
        if len(paragraph) <= max_chars:
            yield paragraph
            continue
        for sentence in SENTENCE_END.split(paragraph):
            if len(sentence) <= max_chars:
                yield sentence
            else:
                yield from _by_words(sentence, max_chars)


def _by_words(text: str, max_chars: int) -> Iterator[str]:
    current = ""
    for word in text.split(" "):
        while len(word) > max_chars:  # a "word" longer than a chunk (a URL, a hash)
            if current:
                yield current
                current = ""
            yield word[:max_chars]
            word = word[max_chars:]
        joined = f"{current} {word}" if current else word
        if len(joined) <= max_chars:
            current = joined
        else:
            yield current
            current = word
    if current:
        yield current


def _tail(text: str, size: int) -> str:
    """At most the last `size` characters, starting at a word boundary.

    No space in that window (one giant "word") = no overlap, rather than half a word."""
    if size == 0:
        return ""
    if len(text) <= size:
        return text
    tail = text[-size:]
    space = tail.find(" ")
    return tail[space + 1 :] if space != -1 else ""
