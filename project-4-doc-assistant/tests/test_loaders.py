import json
import sqlite3
from pathlib import Path

import pytest

from doc_assistant.cli import main
from doc_assistant.loaders import drop_repeated_lines, load_arxiv, load_files, useful_title

FILES = Path(__file__).parent / "fixtures" / "files"
PAPER = {
    "arxiv_id": "2610.00001",
    "version": 2,
    "title": "Retrieval  for\nEveryone",
    "authors": ["A. Author", "B. Author"],
    "summary": "We study retrie-\nval. It works.",
    "published": "2026-10-17T22:31:56Z",
    "primary_category": "cs.CL",
    "abs_url": "https://arxiv.org/abs/2610.00001v2",
}


@pytest.fixture
def arxiv_db(tmp_path: Path) -> Path:
    """A small copy of Project 2's table layout."""
    path = tmp_path / "scraper.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE records (source TEXT, key TEXT, data TEXT)")
        conn.executemany("INSERT INTO records VALUES (?, ?, ?)", [
            ("arxiv", "2610.00001", json.dumps(PAPER)),
            ("arxiv", "2610.00002", json.dumps({"arxiv_id": "2610.00002"})),  # no summary
            ("quotes", "q1", json.dumps({"text": "not a paper"})),
        ])  # fmt: skip
    conn.close()
    return path


def test_arxiv_papers_become_documents(arxiv_db: Path) -> None:
    result = load_arxiv(arxiv_db)
    [paper] = result.documents
    assert paper.key == "arxiv:2610.00001" and paper.source == "arxiv"
    assert paper.title == "Retrieval for Everyone"
    assert paper.text == "We study retrieval. It works."
    assert paper.metadata["authors"] == "A. Author, B. Author"
    assert paper.metadata["published"] == "2026-10-17"
    assert paper.metadata["url"] == "https://arxiv.org/abs/2610.00001v2"
    [bad] = result.skipped
    assert bad.path == "arxiv:2610.00002" and "unexpected record format" in bad.reason


def test_arxiv_database_is_opened_read_only(arxiv_db: Path) -> None:
    before = arxiv_db.read_bytes()
    load_arxiv(arxiv_db)
    assert arxiv_db.read_bytes() == before


def test_missing_arxiv_database(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Project 2 database not found"):
        load_arxiv(tmp_path / "nope.db")


def test_files_load_with_pages_titles_and_reasons() -> None:
    result = load_files(FILES)
    by_key = {d.key: d for d in result.documents}
    assert sorted(by_key) == [
        "file:guide.pdf",
        "file:notes/plain.txt",
        "file:notes/rag.md",
        "file:report.pdf",
    ]

    guide = by_key["file:guide.pdf"]
    assert guide.title == "RAG Field Guide"  # from the PDF's metadata
    assert [s.page for s in guide.sections] == [1, 2]
    assert "turned into an embedding, then" in guide.sections[0].text  # hyphen joined
    assert guide.sections[1].text.startswith("pgvector stores")

    rag = by_key["file:notes/rag.md"]
    assert rag.title == "RAG notes"  # first "# " heading
    assert rag.sections[0].page is None
    assert by_key["file:notes/plain.txt"].title == "plain"  # file name without suffix

    assert {s.path: s.reason for s in result.skipped} == {
        "latin1.txt": "not UTF-8 text",
        "locked.pdf": "encrypted PDF (password protected)",
        "notes/empty.txt": "no text left after cleaning",
        "scan.pdf": "no text layer: probably a scan (would need OCR)",
    }


def test_hidden_and_unsupported_files_are_ignored() -> None:
    result = load_files(FILES)
    seen = [d.key for d in result.documents] + [s.path for s in result.skipped]
    assert not any("hidden" in key or "picture" in key for key in seen)


def test_loading_is_repeatable() -> None:
    first, second = load_files(FILES), load_files(FILES)
    assert [d.content_hash for d in first.documents] == [d.content_hash for d in second.documents]


def test_not_a_folder(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        load_files(tmp_path / "missing")


def test_cli_inspect(arxiv_db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["inspect", "--arxiv-db", str(arxiv_db), "--files", str(FILES), "--show", "1"])
    out = capsys.readouterr().out
    assert code == 0
    assert "documents: 5  arxiv=1  file=4" in out
    assert "skipped:   5" in out and "scan.pdf: no text layer" in out
    assert "--- arxiv:2610.00001 #0" in out


def test_cli_reports_bad_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", "--arxiv-db", str(tmp_path / "x.db")]) == 2
    assert "error: Project 2 database not found" in capsys.readouterr().err
    assert main(["inspect", "--no-arxiv", "--files", str(FILES), "--overlap", "900"]) == 2


def test_running_headers_and_footers_are_removed() -> None:
    report = {d.key: d for d in load_files(FILES).documents}["file:report.pdf"]
    texts = [s.text for s in report.sections]
    assert [s.page for s in report.sections] == [1, 2, 3, 4]
    assert report.title == "report"  # its metadata title is reportlab's "untitled"
    assert texts[0] == "Revenue grew in the northern region. Costs stayed flat. Hiring slowed."
    assert not any("Page" in t for t in texts)  # "Page 1 of 4" ... "Page 4 of 4"
    # The same words INSIDE a page body are kept: only top/bottom lines are candidates.
    assert "ACME Quarterly Report - Confidential means internal only." in texts[1]


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        (["Head\nbody one\nFoot 1", "Head\nbody two\nFoot 2"], None),  # < 3 pages: untouched
        (["H\na\nb\nc\nF 1", "H\nd\ne\nf\nF 2", "H\ng\nh\ni\nF 3"],
         ["a\nb\nc", "d\ne\nf", "g\nh\ni"]),
        # A short page: the body (lines that differ only in numbers) is never an "edge".
        (["Item 1", "Item 2", "Item 3"], None),
    ],
)  # fmt: skip
def test_drop_repeated_lines(pages: list[str], expected: list[str] | None) -> None:
    assert drop_repeated_lines(pages) == (pages if expected is None else expected)


@pytest.mark.parametrize(
    ("raw", "kept"),
    [("RAG Field Guide", "RAG Field Guide"), ("untitled", ""), ("Untitled Document", ""),
     ("Microsoft Word - draft3.docx", ""), ("Microsoft Word - Annual Plan", "Annual Plan"),
     ("main.tex", ""), ("paper.dvi", ""),
     ("Attention Is All You Need", "Attention Is All You Need"),
     ],
)  # fmt: skip
def test_placeholder_pdf_titles_are_ignored(raw: str, kept: str) -> None:
    assert useful_title(raw) == kept
