"""Configuration: where files live, and logging setup.

Priority for the database path (highest first):
  1. --db option on the command line          (handled in cli.py)
  2. EXPENSE_TRACKER_DB environment variable
  3. $XDG_DATA_HOME/expense-tracker/expenses.db (Linux standard)
  4. ~/.local/share/expense-tracker/expenses.db
"""

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

APP_NAME = "expense-tracker"
LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def default_db_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if override := env.get("EXPENSE_TRACKER_DB"):  # walrus: assign and test in one step
        return Path(override).expanduser()
    data_home = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data_home) / APP_NAME / "expenses.db"


def configure_logging(log_file: Path, *, verbose: bool = False) -> None:
    """INFO and above go to a log file; the terminal only shows WARNING+ (or DEBUG+ with -v).

    Modules never configure logging themselves; they only call
    logging.getLogger(__name__). The application entry point decides
    where messages go. That is the standard Python logging pattern.
    """
    app_logger = logging.getLogger("expense_tracker")
    for handler in list(app_logger.handlers):  # safe to call twice (tests do)
        app_logger.removeHandler(handler)
        handler.close()
    app_logger.setLevel(logging.DEBUG)
    app_logger.propagate = False

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    app_logger.addHandler(file_handler)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.WARNING)
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    app_logger.addHandler(console)
