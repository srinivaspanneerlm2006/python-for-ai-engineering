"""Rebuild the test files in tests/fixtures/files (committed; run this only to change them).

uv run --no-project --with reportlab --with pypdf python tests/fixtures/make_fixtures.py
"""

from pathlib import Path

from pypdf import PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

FILES = Path(__file__).parent / "files"


def text_pdf(path: Path) -> None:
    canvas = Canvas(str(path), pagesize=A4, invariant=True)  # invariant: same bytes every run
    canvas.setTitle("RAG Field Guide")
    pages = [
        ["Retrieval-augmented generation (RAG) answers questions from your own",
         "documents. First the question is turned into an embed-",
         "ding, then the closest chunks are retrieved."],
        ["pgvector stores the vectors inside PostgreSQL.",
         "An HNSW index makes nearest-neighbour search fast."],
    ]  # fmt: skip
    for lines in pages:
        y = 800
        for line in lines:
            canvas.drawString(72, y, line)
            y -= 16
        canvas.showPage()
    canvas.save()


def report_pdf(path: Path) -> None:
    """4 pages with a running header and footer, which the loader must remove."""
    canvas = Canvas(str(path), pagesize=A4, invariant=True)
    bodies = [
        ["Revenue grew in the northern region.", "Costs stayed flat.", "Hiring slowed."],
        [
            "The new warehouse opened in March.",
            "ACME Quarterly Report - Confidential means",
            "internal only.",
            "Delivery times fell.",
        ],  # header text once, mid-page: kept
        ["Customer surveys improved.", "Support tickets halved.", "Churn was stable."],
        ["Next quarter focuses on exports.", "Two products launch.", "Budgets are set."],
    ]
    for number, body in enumerate(bodies, start=1):
        canvas.drawString(72, 800, "ACME Quarterly Report - Confidential")
        y = 760
        for line in body:
            canvas.drawString(72, y, line)
            y -= 16
        canvas.drawString(72, 60, f"Page {number} of 4")
        canvas.showPage()
    canvas.save()


def blank_pdf(path: Path, password: str | None = None) -> None:
    if password and path.exists():
        return  # encryption adds random ids: rebuilding would change a committed file
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)  # no text at all, like a scanned image
    if password:
        writer.encrypt(password)
    with path.open("wb") as file:
        writer.write(file)


def main() -> None:
    (FILES / "notes").mkdir(parents=True, exist_ok=True)
    (FILES / ".hidden").mkdir(exist_ok=True)
    text_pdf(FILES / "guide.pdf")
    report_pdf(FILES / "report.pdf")
    blank_pdf(FILES / "scan.pdf")
    blank_pdf(FILES / "locked.pdf", password="secret")
    (FILES / "notes/rag.md").write_text(
        "# RAG notes\n\nChunks should be small enough to be specific\n"
        "and big enough to make sense alone.\n\n## Overlap\n\nOverlap keeps boundary facts whole.\n"
    )
    (FILES / "notes/plain.txt").write_text(
        "Cosine similarity compares the angle between two vectors.\n"
    )
    (FILES / "notes/empty.txt").write_text("  \n\n \t\n")
    (FILES / "latin1.txt").write_bytes("café au lait".encode("latin-1"))
    (FILES / "picture.png").write_bytes(b"\x89PNG not really")  # unsupported type: ignored
    (FILES / ".hidden/secret.md").write_text("# Hidden\n\nshould never be loaded\n")


if __name__ == "__main__":
    main()
