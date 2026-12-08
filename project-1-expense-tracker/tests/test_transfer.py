import json
import sqlite3
from pathlib import Path

import pytest

from expense_tracker.errors import DataFileError
from expense_tracker.repository import SQLiteRepository
from expense_tracker.service import ExpenseService
from expense_tracker.transfer import backup_json, export_csv, import_csv, restore_json

HEADER = "date,kind,category,amount,note\n"


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_text(text, encoding=encoding)
    return path


def test_export_then_import_into_new_db_round_trips(sample: ExpenseService, tmp_path: Path) -> None:
    csv_file = tmp_path / "out.csv"
    assert export_csv(sample.transactions(), csv_file) == 6
    with SQLiteRepository(tmp_path / "other.db") as other:
        result = import_csv(other, csv_file)
        assert (result.imported, result.duplicates, result.errors) == (6, 0, [])
        strip_ids = [t.content_key() for t in other.find()]
    assert strip_ids == [t.content_key() for t in sample.transactions()]


def test_import_reports_bad_rows_and_keeps_good_ones(
    repo: SQLiteRepository, tmp_path: Path
) -> None:
    csv_file = write(
        tmp_path / "in.csv",
        HEADER
        + "2026-12-01,expense,food,100,ok\n"
        + "2026-12-01,expense,food,-5,negative\n"
        + "2026-13-01,expense,food,5,bad date\n"
        + ",expense,food,5,no date\n"
        + "2026-12-02,expense,crypto,5,bad category\n"
        + "2026-12-03,income\n"
        + "\n",
    )
    result = import_csv(repo, csv_file)
    assert result.imported == 1
    assert [line for line, _ in result.errors] == [3, 4, 5, 6, 7]
    assert "date is required" in result.errors[2][1]


def test_importing_same_file_twice_skips_duplicates(repo: SQLiteRepository, tmp_path: Path) -> None:
    csv_file = write(
        tmp_path / "in.csv",
        HEADER + "2026-12-01,expense,food,100,a\n" * 2 + "2026-12-01,expense,food,100,b\n",
    )
    first = import_csv(repo, csv_file)
    assert (first.imported, first.duplicates) == (2, 1)  # duplicate inside the file too
    second = import_csv(repo, csv_file)
    assert (second.imported, second.duplicates) == (0, 3)
    assert len(repo.find()) == 2


def test_import_wrong_columns_is_rejected(repo: SQLiteRepository, tmp_path: Path) -> None:
    csv_file = write(tmp_path / "in.csv", "when,what,value\n2026-12-01,food,5\n")
    with pytest.raises(DataFileError, match="missing column"):
        import_csv(repo, csv_file)


def test_import_accepts_excel_bom(repo: SQLiteRepository, tmp_path: Path) -> None:
    csv_file = write(tmp_path / "in.csv", HEADER + "2026-12-01,expense,food,5,\n", "utf-8-sig")
    assert import_csv(repo, csv_file).imported == 1


def test_import_missing_or_binary_file(repo: SQLiteRepository, tmp_path: Path) -> None:
    with pytest.raises(DataFileError, match="not found"):
        import_csv(repo, tmp_path / "nope.csv")
    binary = tmp_path / "bin.csv"
    binary.write_bytes(b"\xff\xfe\x00\x81garbage")
    with pytest.raises(DataFileError):
        import_csv(repo, binary)


def test_import_failure_half_way_rolls_back(
    repo: SQLiteRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_file = write(
        tmp_path / "in.csv",
        HEADER + "2026-12-01,expense,food,1,a\n" + "2026-12-02,expense,food,2,b\n",
    )
    real_add = repo.add
    calls = 0

    def flaky_add(tx):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 2:
            raise sqlite3.OperationalError("disk I/O error (simulated)")
        return real_add(tx)

    monkeypatch.setattr(repo, "add", flaky_add)  # mocking: swap a method for this test only
    with pytest.raises(sqlite3.OperationalError):
        import_csv(repo, csv_file)
    monkeypatch.undo()
    assert repo.find() == []  # the first row was rolled back too


def test_backup_and_restore_round_trip(sample: ExpenseService, tmp_path: Path) -> None:
    sample.set_budget("food", "3000")
    backup = tmp_path / "backup.json"
    assert backup_json(sample.repository, backup) == (6, 1)
    original = sample.transactions()

    sample.delete(1)
    sample.add("expense", "1", "other")
    assert restore_json(sample.repository, backup) == (6, 1)
    assert sample.transactions() == original  # ids are preserved too
    assert len(sample.repository.find_budgets()) == 1


def test_restore_rejects_bad_files_without_touching_data(
    sample: ExpenseService, tmp_path: Path
) -> None:
    bad_files = {
        "broken.json": "{not json",
        "other.json": json.dumps({"format": "something-else"}),
        "version.json": json.dumps({"format": "expense-tracker-backup", "version": 2}),
        "record.json": json.dumps(
            {
                "format": "expense-tracker-backup",
                "version": 1,
                "transactions": [{"id": 1, "date": "2026-12-01", "kind": "loan"}],
                "budgets": [],
            }
        ),
    }
    for name, text in bad_files.items():
        with pytest.raises(DataFileError):
            restore_json(sample.repository, write(tmp_path / name, text))
    assert len(sample.transactions()) == 6
