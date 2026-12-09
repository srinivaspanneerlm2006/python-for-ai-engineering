"""Domain errors. They know nothing about HTTP; main.py maps them to status codes.

DomainError    -> 422 Unprocessable Content (the request was understood but breaks a rule)
NotFoundError  -> 404 Not Found
AuthError      -> 401 Unauthorized (no login, or a bad / expired token)
ConflictError  -> 409 Conflict (e.g. that email is already registered)
"""


class DomainError(Exception):
    """A business rule was broken, e.g. 'salary' used as an expense category."""


class NotFoundError(Exception):
    """The requested thing does not exist."""


class AuthError(Exception):
    """Not logged in, or the login could not be checked. Message is safe to show."""


class ConflictError(Exception):
    """The request clashes with what is already stored."""
