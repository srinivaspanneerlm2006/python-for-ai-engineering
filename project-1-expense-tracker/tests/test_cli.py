"""End-to-end: call main() exactly like the terminal would, against a temp database."""

from pathlib import Path

import pytest

from expense_tracker.cli import main


@pytest.fixture
def run(db_path: Path, capsys: pytest.CaptureFixture[str]):  # type: ignore[no-untyped-def]
    """Helper: run('add', ...) -> (exit_code, stdout, stderr)."""

    def _run(*args: str) -> tuple[int, str, str]:
        code = main(["--db", str(db_path), *args])
        out = capsys.readouterr()
        return code, out.out, out.err

    return _run


def test_add_list_summary_flow(run) -> None:  # type: ignore[no-untyped-def]
    assert run("add", "income", "50000", "salary", "--date", "2026-12-01")[0] == 0
    code, out, _ = run(
        "add", "Expense", "120.50", "food", "--date", "2026-12-02", "--note", "lunch"
    )
    assert code == 0 and "#2" in out and "-₹120.50" in out

    code, out, _ = run("list", "--month", "2026-12")
    assert "2 transaction(s)" in out and "Balance:     ₹49,879.50" in out

    run("budget", "food", "100", "--month", "2026-12")
    code, out, _ = run("summary", "--month", "2026-12")
    assert "EXCEEDED" in out and "120%" in out


def test_errors_give_exit_code_1_and_message(run) -> None:  # type: ignore[no-untyped-def]
    code, _, err = run("add", "expense", "abc", "food")
    assert code == 1 and "not a valid amount" in err
    code, _, err = run("delete", "7")
    assert code == 1 and "No transaction with id 7" in err


def test_bad_syntax_exits_with_code_2(run) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as exc:
        run("add", "loan", "5", "food")  # 'loan' not in choices
    assert exc.value.code == 2


def test_edit_and_delete(run) -> None:  # type: ignore[no-untyped-def]
    run("add", "expense", "10", "food", "--date", "2026-12-01")
    code, out, _ = run("edit", "1", "--category", "health")
    assert code == 0 and "health" in out
    assert run("delete", "1")[0] == 0
    assert "No transactions found." in run("list")[1]


def test_restore_needs_confirmation(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    backup = str(tmp_path / "b.json")
    run("add", "expense", "10", "food", "--date", "2026-12-01")
    assert run("backup", backup)[0] == 0
    code, _, err = run("restore", backup)
    assert code == 1 and "--yes" in err
    assert run("restore", backup, "--yes")[0] == 0


def test_export_import_and_log_file(run, tmp_path: Path, db_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("add", "expense", "10", "food", "--date", "2026-12-01")
    csv_file = str(tmp_path / "x.csv")
    assert "Exported 1" in run("export", csv_file)[1]
    assert "skipped 1 duplicate" in run("import", csv_file)[1]
    log_text = (db_path.parent / "test.db.log").read_text(encoding="utf-8")
    assert "Added transaction id=1" in log_text
