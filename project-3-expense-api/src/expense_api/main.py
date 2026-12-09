"""Builds the FastAPI app: routes + error handlers + the storage to use.

    HTTP request -> uvicorn (server) -> FastAPI app -> route -> service -> repository -> PostgreSQL
                                           ↑
                         DomainError / NotFoundError -> JSON error with the right status

create_app() has no side effects at import time; app.py calls it for the real server.
Tests call create_app(repository=...) to get a fresh app with the storage they want.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import sessionmaker

from expense_api.config import Settings
from expense_api.db import make_engine
from expense_api.errors import DomainError, NotFoundError
from expense_api.repository import InMemoryTransactionRepository, TransactionRepository
from expense_api.routes import router
from expense_api.service import TransactionService
from expense_api.sql_repository import SqlTransactionRepository

DESCRIPTION = """
Track income and expenses over HTTP. Same rules as the Project 1 Expense Tracker:
separate income and expense categories, and money as exact decimals
(send `"amount": "125.50"`; responses also give `amount_paise`, an integer).
"""


def build_repository(settings: Settings) -> tuple[TransactionRepository, Callable[[], None]]:
    """(repository, cleanup). Cleanup closes the database connection pool on shutdown."""
    if settings.expense_api_storage == "memory":
        return InMemoryTransactionRepository(), lambda: None
    engine = make_engine(settings.database_url())
    # expire_on_commit=False: row objects stay readable after COMMIT (we convert them after)
    sessions = sessionmaker(engine, expire_on_commit=False)
    return SqlTransactionRepository(sessions), engine.dispose


def create_app(
    repository: TransactionRepository | None = None, settings: Settings | None = None
) -> FastAPI:
    cleanup: Callable[[], None] = lambda: None  # noqa: E731
    if repository is None:
        repository, cleanup = build_repository(settings or Settings())
    storage = "memory" if isinstance(repository, InMemoryTransactionRepository) else "postgres"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield  # the server runs here
        cleanup()  # on shutdown: close pooled database connections

    app = FastAPI(title="Expense API", version="0.2.0", description=DESCRIPTION, lifespan=lifespan)
    app.state.service = TransactionService(repository)
    app.state.storage = storage
    app.include_router(router)

    @app.exception_handler(NotFoundError)
    def not_found(request: Request, error: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=status.HTTP_404_NOT_FOUND)

    @app.exception_handler(DomainError)
    def broken_rule(request: Request, error: DomainError) -> JSONResponse:
        return JSONResponse(
            {"detail": str(error)}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        )

    return app
