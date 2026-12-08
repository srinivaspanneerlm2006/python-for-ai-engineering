"""GPay statement import: parsing, category suggestions, rules, service, CLI and web."""

import json
from datetime import date
from pathlib import Path

import pytest

from expense_tracker import gpay
from expense_tracker.cli import main
from expense_tracker.errors import DataFileError, NotFoundError, ValidationError
from expense_tracker.models import Category, CategoryRule, Kind
from expense_tracker.repository import SQLiteRepository
from expense_tracker.service import ExpenseService, ImportChoice
from expense_tracker.web.server import WebApp

STATEMENT = """Transaction statement period
01 November 2026 - 30 November 2026
Sent ₹18,525 Received ₹52,600
Date & time Transaction details Amount
01 Nov, 2026
08:15 AM
Paid to MURUGAN TEA STALL
UPI Transaction ID: 430612345678
Paid by State Bank of India 1234
₹25
01 Nov, 2026 09:00 AM Received from ACME SOFTWARE SALARY UPI Transaction ID: 430612345679 Paid to State Bank of India 1234 ₹50,000
03 Nov, 2026
Paid to Ravi (Room Owner)
UPI Transaction ID: 430612345680
₹18,000.00
05 Nov, 2026 Self transfer to State Bank of India 9999 ₹500
07 Nov, 2026 Received from SRI SCRAP TRADERS UPI Transaction ID: 430612345681 ₹2,600
09 Nov, 2026 Paid to Broken Row UPI Transaction ID: 430612345682
Page 1 of 1"""  # noqa: E501


def make_pdf(lines: list[str]) -> bytes:
    """Build a tiny but real PDF (one page, Helvetica text) without any PDF library."""

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 10 Tf", "14 TL", "40 800 Td"]
    ops += [f"({esc(line)}) Tj T*" for line in lines] + ["ET"]
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


# Helvetica in a hand-made PDF cannot draw ₹, so the PDF version uses "Rs." (also accepted).
PDF_LINES = [line.replace("₹", "Rs. ") for line in STATEMENT.splitlines()]


@pytest.fixture
def statement_pdf() -> bytes:
    return make_pdf(PDF_LINES)


# ---------------- parsing ----------------


def test_parse_statement_reads_rows_and_skips_noise() -> None:
    parsed = gpay.parse_statement(STATEMENT)
    assert [(e.occurred_on, e.kind, e.amount_paise, e.payee) for e in parsed.entries] == [
        (date(2026, 11, 1), Kind.EXPENSE, 2500, "Murugan Tea Stall"),
        (date(2026, 11, 1), Kind.INCOME, 5_000_000, "Acme Software Salary"),
        (date(2026, 11, 3), Kind.EXPENSE, 1_800_000, "Ravi (Room Owner)"),
        (date(2026, 11, 7), Kind.INCOME, 260_000, "Sri Scrap Traders"),
    ]
    assert parsed.entries[0].reference == "430612345678"
    assert parsed.entries[0].note == "Murugan Tea Stall · UPI 430612345678"
    assert (parsed.self_transfers, parsed.unreadable) == (1, 1)


def test_extract_text_from_a_real_pdf(statement_pdf: bytes) -> None:
    parsed = gpay.parse_statement(gpay.extract_text(statement_pdf))
    assert [e.amount_paise for e in parsed.entries] == [2500, 5_000_000, 1_800_000, 260_000]


@pytest.mark.parametrize(
    ("data", "message"),
    [(b"hello", "not a PDF"), (b"%PDF-1.4 garbage", "Could not read"),
     (b"%PDF-" + b"0" * (gpay.MAX_PDF_BYTES), "too large")],
)  # fmt: skip
def test_extract_text_rejects_bad_files(data: bytes, message: str) -> None:
    with pytest.raises(DataFileError, match=message):
        gpay.extract_text(data)


def test_suggestions_prefer_user_rules_and_respect_kind() -> None:
    tea, salary, room, scrap = gpay.parse_statement(STATEMENT).entries
    assert gpay.suggest_category(tea, []) == (Category.FOOD, "builtin")
    assert gpay.suggest_category(salary, []) == (Category.SALARY, "builtin")
    assert gpay.suggest_category(room, []) is None
    rules = [
        CategoryRule("ravi (room owner)", Category.RENT),
        CategoryRule("Murugan Tea", Category.OTHER),
    ]
    assert gpay.suggest_category(room, rules) == (Category.RENT, "rule")
    assert gpay.suggest_category(tea, rules) == (Category.OTHER, "rule")  # user rule beats builtin
    # an expense-category rule never labels income, and 'tea' does not match 'team'
    assert gpay.suggest_category(scrap, [CategoryRule("scrap", Category.FOOD)]) is None
    team = gpay.StatementEntry(date(2026, 11, 1), Kind.EXPENSE, 100, "Team Sports")
    assert gpay.suggest_category(team, []) is None


def test_category_rule_validation() -> None:
    assert CategoryRule("  Murugan   TEA ", Category.FOOD).keyword == "murugan tea"
    with pytest.raises(ValidationError):
        CategoryRule("   ", Category.FOOD)
    with pytest.raises(ValidationError):
        CategoryRule("x" * 51, Category.FOOD)


# ---------------- repository + service ----------------


def test_rules_are_stored_and_deleted(repo: SQLiteRepository) -> None:
    repo.set_rule(CategoryRule("murugan tea", Category.FOOD))
    repo.set_rule(CategoryRule("Murugan Tea", Category.OTHER))  # upsert: same keyword
    assert repo.find_rules() == [CategoryRule("murugan tea", Category.OTHER)]
    repo.delete_rule("MURUGAN TEA")
    assert repo.find_rules() == []
    with pytest.raises(NotFoundError):
        repo.delete_rule("nothing")


def test_preview_import_remember_and_reimport(
    service: ExpenseService, statement_pdf: bytes
) -> None:
    preview = service.preview_gpay(statement_pdf)
    assert [c.source for c in preview.candidates] == ["builtin", "builtin", "none", "none"]
    assert not any(c.duplicate for c in preview.candidates)

    picks = {"Ravi (Room Owner)": Category.RENT, "Sri Scrap Traders": Category.SCRAP_BUSINESS}
    choices = [
        ImportChoice(c.entry, picks.get(c.entry.payee, c.category)) for c in preview.candidates
    ]
    result = service.import_gpay(choices)
    assert (result.imported, result.duplicates, result.rules_saved) == (4, 0, 4)
    assert service.month_report("2026-11").spending_by_category == {
        Category.RENT: 1_800_000, Category.FOOD: 2500,
    }  # fmt: skip

    # Next time: same statement -> all duplicates, and the review rows are now remembered.
    again = service.preview_gpay(statement_pdf)
    assert all(c.duplicate for c in again.candidates)
    assert [c.source for c in again.candidates] == ["rule"] * 4
    assert service.import_gpay(choices).duplicates == 4


def test_import_rejects_wrong_kind_category_and_saves_nothing(
    service: ExpenseService, statement_pdf: bytes
) -> None:
    preview = service.preview_gpay(statement_pdf)
    bad = [ImportChoice(c.entry, Category.FOOD) for c in preview.candidates]  # food for income rows
    with pytest.raises(ValidationError):
        service.import_gpay(bad)
    assert service.transactions() == [] and service.rules() == []


def test_preview_without_payments_is_an_error(service: ExpenseService) -> None:
    with pytest.raises(ValidationError, match="No GPay payments"):
        service.preview_gpay(make_pdf(["Hello, this is not a statement"]))


# ---------------- CLI ----------------


def test_cli_import_gpay_with_review(
    db_path: Path, tmp_path: Path, statement_pdf: bytes,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    pdf = tmp_path / "gpay.pdf"
    pdf.write_bytes(statement_pdf)
    answers = iter(
        ["food", "rent", "scrap business", "y"]
    )  # 'food' is invalid for nothing; see below
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    # Ravi is asked first: 'food' is accepted (expense). Then scrap traders: 'rent' is
    # refused (not income) and the question repeats; 'scrap business' is accepted.
    assert main(["--db", str(db_path), "import-gpay", str(pdf)]) == 0
    out = capsys.readouterr().out
    assert "NEEDS REVIEW" in out and "not an income category" in out
    assert "Imported 4, skipped 0 duplicate(s), remembered 4 payee rule(s)" in out

    assert main(["--db", str(db_path), "import-gpay", str(pdf), "--yes"]) == 0
    assert "Nothing new to import" in capsys.readouterr().out

    assert main(["--db", str(db_path), "rules"]) == 0
    assert "ravi (room owner)" in capsys.readouterr().out


def test_cli_import_gpay_cancel_and_missing_file(
    db_path: Path, tmp_path: Path, statement_pdf: bytes,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    pdf = tmp_path / "gpay.pdf"
    pdf.write_bytes(statement_pdf)
    answers = iter(["", "", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert main(["--db", str(db_path), "import-gpay", str(pdf)]) == 0
    assert "Cancelled" in capsys.readouterr().out
    assert main(["--db", str(db_path), "import-gpay", str(tmp_path / "missing.pdf")]) == 1


def test_cli_rules_add_and_delete(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = ["--db", str(db_path)]
    assert main([*db, "rules", "--add", "Kumar Mess", "food"]) == 0
    assert "'kumar mess' -> food" in capsys.readouterr().out
    assert main([*db, "rules", "--delete", "kumar mess"]) == 0
    assert "No rules yet" in capsys.readouterr().out


# ---------------- web ----------------


def test_web_preview_and_import(db_path: Path, statement_pdf: bytes) -> None:
    app = WebApp(db_path, today=lambda: date(2026, 12, 5))
    response = app.dispatch("POST", "/api/gpay/preview", statement_pdf, "application/pdf")
    assert response.status == 200
    data = json.loads(response.body)
    assert len(data["rows"]) == 4 and data["self_transfers"] == 1
    rows = data["rows"]
    rows[2]["category"] = "rent"
    body = json.dumps({"rows": rows, "remember": True}).encode()
    result = json.loads(app.dispatch("POST", "/api/gpay/import", body, "application/json").body)
    assert result == {"imported": 4, "duplicates": 0, "rules_saved": 3}  # 'other' is not remembered


@pytest.mark.parametrize(
    ("path", "body", "content_type"),
    [("/api/gpay/preview", b"%PDF-", "application/json"),
     ("/api/gpay/preview", b"not a pdf", "application/pdf"),
     ("/api/gpay/import", b'{"rows": []}', "application/json"),
     ("/api/gpay/import", b'{"rows": [{"date": "2026-11-01", "kind": "income", "amount_paise": 5,'
      b' "payee": "x", "reference": "", "category": "food"}]}', "application/json"),
     ("/api/gpay/import", b'{"rows": [{"date": "", "kind": "expense", "amount_paise": 5,'
      b' "payee": "x", "category": "food"}]}', "application/json"),
     ("/api/gpay/import", b'{"rows": [{"date": "2026-11-01", "kind": "expense", "amount_paise": 5,'
      b' "payee": "x", "reference": "<script>", "category": "food"}]}', "application/json")],
)  # fmt: skip
def test_web_gpay_rejects_bad_input(
    db_path: Path, path: str, body: bytes, content_type: str
) -> None:
    app = WebApp(db_path)
    assert app.dispatch("POST", path, body, content_type).status == 400
