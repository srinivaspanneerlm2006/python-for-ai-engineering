import random

import pytest

from doc_assistant.chunking import ChunkSettings, chunk_document, split_text
from doc_assistant.documents import Document, Section

SMALL = ChunkSettings(max_chars=120, overlap_chars=30)


def doc(*sections: Section) -> Document:
    return Document("file:test.md", "file", "Test", sections)


def words(n: int, seed: int = 0) -> str:
    rng = random.Random(seed)
    return " ".join(rng.choice(["alpha", "beta", "gamma", "delta", "vector"]) for _ in range(n))


def test_short_text_is_one_chunk() -> None:
    [chunk] = chunk_document(doc(Section("A short note.")))
    assert chunk.text == "A short note." and chunk.ordinal == 0 and chunk.page is None


def test_paragraphs_are_packed_together_until_full() -> None:
    text = "\n\n".join(["First paragraph here.", "Second one.", "Third one."])
    assert split_text(text, SMALL) == [text]


@pytest.mark.parametrize("seed", range(20))
def test_no_chunk_is_ever_too_big_and_no_word_is_cut(seed: int) -> None:
    rng = random.Random(seed)
    paragraphs = [words(rng.randint(1, 80), seed + i) + "." for i in range(rng.randint(1, 8))]
    text = "\n\n".join(paragraphs)
    chunks = split_text(text, SMALL)
    assert all(0 < len(c) <= SMALL.max_chars for c in chunks)
    vocabulary = {"alpha", "beta", "gamma", "delta", "vector"}
    for chunk in chunks:
        assert {w.strip(".") for w in chunk.split()} <= vocabulary  # only whole words


@pytest.mark.parametrize("seed", range(10))
def test_every_word_of_the_text_is_in_some_chunk_in_order(seed: int) -> None:
    rng = random.Random(seed)
    # Unique numbered words, so the overlap between two chunks can be found exactly.
    text = " ".join(f"w{i}" + ("." if rng.random() < 0.1 else "") for i in range(300))
    chunks = split_text(text, SMALL)
    # Removing each chunk's overlap must give back the original text.
    rebuilt = chunks[0].split()
    for chunk in chunks[1:]:
        tokens = chunk.split()
        overlap = next(
            k for k in range(len(tokens), -1, -1) if rebuilt[len(rebuilt) - k :] == tokens[:k]
        )
        rebuilt += tokens[overlap:]
    assert rebuilt == text.split()


def test_neighbouring_chunks_overlap() -> None:
    sentences = [f"Fact number {i} is stated in this sentence." for i in range(12)]
    chunks = split_text(" ".join(sentences), SMALL)
    assert len(chunks) > 2
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after.split()[0] in before.split()[-8:]  # the next chunk starts with the last words


def test_long_sentences_split_at_sentence_ends_first() -> None:
    text = "Alpha beta gamma delta. " * 10
    for chunk in split_text(text.strip(), SMALL):
        assert chunk.endswith(".")


def test_a_giant_word_is_cut_into_pieces() -> None:
    url = "https://example.com/" + "x" * 300
    chunks = split_text(url, SMALL)
    assert all(len(c) <= SMALL.max_chars for c in chunks)
    assert "".join(chunks) == url


def test_chunks_never_cross_pages_and_keep_their_page() -> None:
    document = doc(Section(words(60, 1), page=1), Section("Page two text.", page=2))
    chunks = chunk_document(document, SMALL)
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert chunks[-1].text == "Page two text." and chunks[-1].page == 2
    assert all(c.page == 1 for c in chunks[:-1])


def test_no_overlap_setting() -> None:
    chunks = split_text(words(100), ChunkSettings(max_chars=120, overlap_chars=0))
    assert " ".join(chunks).split() == words(100).split()


@pytest.mark.parametrize(("max_chars", "overlap"), [(50, 0), (200, 100), (200, -1)])
def test_bad_settings_are_refused(max_chars: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        ChunkSettings(max_chars, overlap)


def test_content_hash_follows_the_text() -> None:
    a = doc(Section("same text"))
    assert a.content_hash == doc(Section("same text")).content_hash
    assert a.content_hash != doc(Section("other text")).content_hash
