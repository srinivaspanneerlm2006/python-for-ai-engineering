"""Code around EVERY request (same idea as Project 3):

    request ─▶ size limit ─▶ request id + timing ─▶ route ─▶ security headers ─▶ response

* X-Request-ID: kept if the caller sends a safe one, else made here; in every log line.
* Body size: a request that SAYS it is bigger than the upload limit is refused (413)
  before anything reads it. (A chunked upload has no Content-Length: the upload route
  still checks the real size, but the multipart parser has read it to a temp file by then.)
* Security headers for the web page: no framing (clickjacking), no MIME sniffing, and a
  Content-Security-Policy that only runs OUR script files: document text shown on the page
  can never run as code, even if a bug put it into the HTML.
"""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

from doc_assistant.api.problems import problem
from doc_assistant.loaders import MAX_FILE_BYTES

logger = logging.getLogger("doc_assistant.requests")
HEADER = "X-Request-ID"
SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024  # the file plus multipart headers
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
    "style-src 'self'; script-src 'self'; frame-ancestors 'none'",
}

CallNext = Callable[[Request], Awaitable[Response]]


def choose_request_id(sent: str | None) -> str:
    return sent if sent is not None and SAFE_ID.fullmatch(sent) else uuid.uuid4().hex


async def handle(request: Request, call_next: CallNext) -> Response:
    request_id = choose_request_id(request.headers.get(HEADER))
    request.state.request_id = request_id
    started = time.perf_counter()
    status = 500
    try:
        response = _too_large(request) or await call_next(request)
        status = response.status_code
        response.headers[HEADER] = request_id
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response
    finally:
        # Path only: never the body or query (questions can be personal), never the token.
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.log(logging.ERROR if status >= 500 else logging.INFO,
                   "[%s] %s %s -> %s (%s ms)", request_id, request.method, request.url.path,
                   status, duration_ms)  # fmt: skip


def _too_large(request: Request) -> Response | None:
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        return problem(413, "/problems/too-large", "Request too large",
                       f"The limit is {MAX_FILE_BYTES // (1024 * 1024)} MB.")  # fmt: skip
    return None
