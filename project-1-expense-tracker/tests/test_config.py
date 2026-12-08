from pathlib import Path

from expense_tracker.config import default_db_path


def test_env_override_wins() -> None:
    env = {"EXPENSE_TRACKER_DB": "/data/my.db", "XDG_DATA_HOME": "/x"}
    assert default_db_path(env) == Path("/data/my.db")


def test_xdg_then_home_fallback() -> None:
    assert default_db_path({"XDG_DATA_HOME": "/x"}) == Path("/x/expense-tracker/expenses.db")
    expected = Path.home() / ".local/share/expense-tracker/expenses.db"
    assert default_db_path({}) == expected
