"""Logging: one line per request, with a request id that ties all lines of a request together.

    text (reading on your laptop):
      2026-12-10 09:15:02 INFO  expense_api.requests [3f9c1a...] POST /transactions -> 201 (6.1 ms)

    json (for log tools: Loki, CloudWatch, Datadog, ... search and graph by field):
      {"time": "2026-12-10T03:45:02.123Z", "level": "INFO", "logger": "expense_api.requests",
       "message": "POST /transactions -> 201", "request_id": "3f9c1a...", "method": "POST",
       "path": "/transactions", "status": 201, "duration_ms": 6.1, "user_id": 1}

The request id lives in a ContextVar: a variable with its own value for each request,
even when many requests run at the same time. Any log line written while handling a
request automatically carries that request's id.

What is NEVER logged: request bodies (passwords!), the Authorization header (tokens),
query strings (search text is personal). Path, method, status, time and user id only.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

LogFormat = Literal["text", "json"]
# Extra fields our code passes with logger.info(..., extra={...}); copied into JSON lines.
FIELDS = ("method", "path", "status", "duration_ms", "user_id")


class RequestIdFilter(logging.Filter):
    """Stamps every record with the current request's id (or '-' outside a request)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for field in FIELDS:
            if hasattr(record, field):
                line[field] = getattr(record, field)
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


TEXT_FORMAT = "%(asctime)s %(levelname)-5s %(name)s [%(request_id)s] %(message)s"


def configure_logging(level: str = "INFO", fmt: LogFormat = "text") -> None:
    """Send the app's logs (the 'expense_api' logger tree) to stderr.

    Only our own logger: uvicorn and SQLAlchemy keep their own settings. Calling it
    again replaces the handler instead of adding a second one (no doubled lines).
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(
        JsonFormatter() if fmt == "json" else logging.Formatter(TEXT_FORMAT, "%Y-%m-%d %H:%M:%S")
    )
    logger = logging.getLogger("expense_api")
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False
