"""ONE error shape for the whole API: RFC 9457 "Problem Details for HTTP APIs".

Before M3 errors came in three shapes, so a client needed three parsers:
    {"detail": "Transaction 99 not found"}                    our 404
    {"detail": "'salary' is not an expense category ..."}     our rule errors
    {"detail": [{"loc": [...], "msg": ..., "type": ...}]}     FastAPI's validation errors

Now every error, from every source, is:
    HTTP/1.1 422
    Content-Type: application/problem+json
    {"type": "/problems/validation-error",       <- stable id: client CODE checks this
     "title": "Your request has invalid fields", <- short, same for every error of this type
     "status": 422,
     "detail": "1 field is invalid",             <- this occurrence, for PEOPLE
     "errors": [{"field": "body.amount", "message": "Input should be greater than 0"}]}
"""

import logging
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from expense_api.errors import AuthError, ConflictError, DomainError, NotFoundError
from expense_api.schemas import FieldError, Problem

logger = logging.getLogger(__name__)
MEDIA_TYPE = "application/problem+json"

# Shown in /docs for every route, so clients know the error shape up front.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": Problem, "description": "Invalid input or a broken business rule"},
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": Problem, "description": "Not found"}}
UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": Problem, "description": "Not logged in, or the token is invalid / expired"}
}
CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"model": Problem, "description": "Already exists"}
}


def problem_response(
    status: int,
    type_: str,
    title: str,
    detail: str,
    errors: list[FieldError] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = Problem(type=type_, title=title, status=status, detail=detail, errors=errors)
    return JSONResponse(
        body.model_dump(exclude_none=True),
        status_code=status,
        media_type=MEDIA_TYPE,
        headers=headers,
    )


def field_errors(raw: Sequence[Any]) -> list[FieldError]:
    """FastAPI's {"loc": ["body", "amount"], "msg": ...} -> {"field": "body.amount", ...}"""
    return [
        FieldError(
            field=".".join(str(part) for part in error["loc"]),
            message=str(error["msg"]).removeprefix("Value error, "),
        )
        for error in raw
    ]


def install_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        errors = field_errors(error.errors())
        count = f"{len(errors)} field is" if len(errors) == 1 else f"{len(errors)} fields are"
        return problem_response(
            422, "/problems/validation-error", "Your request has invalid fields",
            f"{count} invalid", errors,
        )  # fmt: skip

    @app.exception_handler(DomainError)
    def broken_rule(request: Request, error: DomainError) -> JSONResponse:
        return problem_response(
            422, "/problems/rule-violation", "The request breaks a business rule", str(error)
        )

    @app.exception_handler(NotFoundError)
    def not_found(request: Request, error: NotFoundError) -> JSONResponse:
        return problem_response(404, "/problems/not-found", "Not found", str(error))

    @app.exception_handler(AuthError)
    def unauthorized(request: Request, error: AuthError) -> JSONResponse:
        # WWW-Authenticate tells the client HOW to log in (required with 401 by HTTP).
        return problem_response(
            401, "/problems/unauthorized", "Authentication required", str(error),
            headers={"WWW-Authenticate": "Bearer"},
        )  # fmt: skip

    @app.exception_handler(ConflictError)
    def conflict(request: Request, error: ConflictError) -> JSONResponse:
        return problem_response(409, "/problems/conflict", "Conflict", str(error))

    @app.exception_handler(HTTPException)
    def http_error(request: Request, error: HTTPException) -> JSONResponse:
        """Starlette's own errors: unknown URL (404), wrong method (405, keeps its Allow header)."""
        phrase = HTTPStatus(error.status_code).phrase
        return problem_response(
            error.status_code, "about:blank", phrase, str(error.detail), headers=error.headers
        )

    @app.exception_handler(Exception)
    def crash(request: Request, error: Exception) -> JSONResponse:
        """A bug. Log everything for us; tell the client nothing internal (no stack trace,
        no SQL, no file paths): those help attackers, not users."""
        # exc_info=error: we are not inside an `except` block, so hand the error over
        # explicitly, or the log would say "NoneType: None" instead of the traceback.
        request_id = getattr(request.state, "request_id", "-")
        logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=error)
        return problem_response(
            500, "/problems/internal-error", "Internal server error",
            f"Something went wrong on our side. It has been logged with id {request_id}.",
            headers={"X-Request-ID": request_id},
        )  # fmt: skip
