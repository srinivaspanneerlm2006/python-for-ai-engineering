"""Middleware: code that wraps EVERY request, before and after the route runs.

    request ─▶ CORS ─▶ log_requests ─▶ (error handlers ─▶ router ─▶ route) ─▶ response
                          │                                                     │
                          └── start timer, pick request id      add X-Request-ID, log 1 line

X-Request-ID: if the caller (a phone app, a gateway) sends one, we keep it, so one id
follows the request through every system. Otherwise we make one. It goes back in the
response header and into every log line, and a 500 error shows it: "tell support this id".
"""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

from expense_api.logging_config import request_id_var

logger = logging.getLogger("expense_api.requests")
HEADER = "X-Request-ID"
# A caller-sent id is copied into our logs: accept only short, plain ids, so nobody can
# inject fake log lines ("abc\n2026-12-10 ERROR ...") or huge strings.
SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def choose_request_id(sent: str | None) -> str:
    return sent if sent is not None and SAFE_ID.fullmatch(sent) else uuid.uuid4().hex


async def log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = choose_request_id(request.headers.get(HEADER))
    # Not reset afterwards on purpose: the server runs each request in its own context,
    # and the 500 handler (which runs after this function) still needs the id.
    request_id_var.set(request_id)
    request.state.request_id = request_id
    started = time.perf_counter()
    status = 500  # if the route crashes, call_next raises and this stays 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers[HEADER] = request_id
        return response
    finally:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.log(
            logging.ERROR if status >= 500 else logging.INFO,
            "%s %s -> %s (%s ms)",
            request.method,
            request.url.path,
            status,
            duration_ms,
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "duration_ms": duration_ms,
                "user_id": getattr(request.state, "user_id", None),
            },
        )
