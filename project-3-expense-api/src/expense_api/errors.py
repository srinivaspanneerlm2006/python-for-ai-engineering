"""Domain errors. They know nothing about HTTP; main.py maps them to status codes.

DomainError    -> 422 Unprocessable Content (the request was understood but breaks a rule)
NotFoundError  -> 404 Not Found
"""


class DomainError(Exception):
    """A business rule was broken, e.g. 'salary' used as an expense category."""


class NotFoundError(Exception):
    """The requested thing does not exist."""
