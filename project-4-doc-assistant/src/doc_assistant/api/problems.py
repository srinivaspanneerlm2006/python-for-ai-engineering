"""ONE error shape for the whole API: RFC 9457 problem+json (same as Project 3).

    {"type": "/problems/model-unavailable", "title": "...", "status": 503, "detail": "..."}

Errors from our own code are ApiError(status, type, title, detail). Errors from the
layers below are translated here, so routes stay free of try/except:
    database down (OperationalError)          -> 503 /problems/database-unavailable
    Gemini failed (LLMError, EmbeddingError)   -> 502 /problems/model-error
    a bug (anything else)                      -> 500, logged with the request id; the client
                                                  gets no stack trace, SQL or file paths
"""

import logging
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException

from doc_assistant.api.schemas import FieldError, Problem
from doc_assistant.embeddings import EmbeddingError
from doc_assistant.llm import LLMError

logger = logging.getLogger(__name__)
MEDIA_TYPE = "application/problem+json"


class ApiError(Exception):
    def __init__(
        self, status: int, type_: str, title: str, detail: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:  # fmt: skip
        super().__init__(detail)
        self.status, self.type, self.title, self.detail = status, type_, title, detail
        self.headers = headers


def responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """For /docs: which errors a route can return, all with the Problem shape."""
    return {s: {"model": Problem, "description": HTTPStatus(s).phrase} for s in statuses}


def problem(
    status: int, type_: str, title: str, detail: str,
    errors: list[FieldError] | None = None, headers: Mapping[str, str] | None = None,
) -> JSONResponse:  # fmt: skip
    body = Problem(type=type_, title=title, status=status, detail=detail, errors=errors)
    return JSONResponse(body.model_dump(exclude_none=True), status, headers, MEDIA_TYPE)


def describe(error: Exception) -> Problem:
    """Errors that can also happen in the middle of a stream (no HTTP status left to set)."""
    if isinstance(error, ApiError):
        return Problem(type=error.type, title=error.title, status=error.status, detail=error.detail)
    if isinstance(error, OperationalError):
        detail = "The database cannot be reached. Try again later."
        return Problem(type="/problems/database-unavailable", title="Database unavailable",
                       status=503, detail=detail)  # fmt: skip
    if isinstance(error, (LLMError, EmbeddingError)):
        return Problem(type="/problems/model-error", title="The language model failed",
                       status=502, detail=str(error))  # fmt: skip
    if isinstance(error, ValueError):
        return Problem(type="/problems/invalid-request", title="Invalid request",
                       status=422, detail=str(error))  # fmt: skip
    return Problem(type="/problems/internal-error", title="Internal server error", status=500,
                   detail="Something went wrong on our side. It has been logged.")  # fmt: skip


def field_errors(raw: Sequence[Any]) -> list[FieldError]:
    return [
        FieldError(field=".".join(str(p) for p in e["loc"]),
                   message=str(e["msg"]).removeprefix("Value error, "))
        for e in raw
    ]  # fmt: skip


def install_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        errors = field_errors(error.errors())
        return problem(422, "/problems/validation-error", "Your request has invalid fields",
                       f"{len(errors)} invalid field(s)", errors)  # fmt: skip

    @app.exception_handler(ApiError)
    def ours(request: Request, error: ApiError) -> JSONResponse:
        return problem(error.status, error.type, error.title, error.detail,
                       headers=error.headers)  # fmt: skip

    @app.exception_handler(HTTPException)
    def starlette(request: Request, error: HTTPException) -> JSONResponse:
        phrase = HTTPStatus(error.status_code).phrase
        return problem(error.status_code, "about:blank", phrase, str(error.detail),
                       headers=error.headers)  # fmt: skip

    def known(request: Request, error: Exception) -> JSONResponse:
        """Expected failures of the layers below (database down, Gemini failed, bad input)."""
        info = describe(error)
        logger.warning("%s on %s: %s", info.type, request.url.path, error)
        return JSONResponse(info.model_dump(exclude_none=True), info.status,
                            media_type=MEDIA_TYPE)  # fmt: skip

    # Registered one by one ON PURPOSE: Starlette sends a handler for plain `Exception` to
    # its outermost error layer, which runs after our middleware and re-raises the error.
    # These expected errors must stay inside, so they get logged with their real status.
    for expected in (OperationalError, LLMError, EmbeddingError, ValueError):
        app.add_exception_handler(expected, known)

    @app.exception_handler(Exception)
    def bug(request: Request, error: Exception) -> JSONResponse:
        """A bug. Log everything for us; tell the client nothing internal."""
        request_id = getattr(request.state, "request_id", "-")
        logger.error("Unhandled error on %s %s", request.method, request.url.path,
                     exc_info=error)  # fmt: skip
        info = describe(RuntimeError())
        info.detail = f"{info.detail} Request id: {request_id}."
        return JSONResponse(info.model_dump(exclude_none=True), 500,
                            {"X-Request-ID": request_id}, MEDIA_TYPE)  # fmt: skip
