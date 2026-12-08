"""Application exception hierarchy.

    Exception
    └── ExpenseTrackerError          catch this to handle "any of our errors"
        ├── ValidationError          bad user/file input (also a ValueError)
        ├── NotFoundError            no transaction with that id
        └── DataFileError            unreadable CSV/JSON file, wrong format, newer DB

The CLI catches ExpenseTrackerError and prints a friendly message.
Anything else is a real bug and should show a full traceback.
"""


class ExpenseTrackerError(Exception):
    """Base class for every error this application raises on purpose."""


class ValidationError(ExpenseTrackerError, ValueError):
    """Input value is not acceptable (amount, date, category, ...)."""


class NotFoundError(ExpenseTrackerError):
    """A requested record does not exist."""


class DataFileError(ExpenseTrackerError):
    """An import/backup file or the database file cannot be used."""
