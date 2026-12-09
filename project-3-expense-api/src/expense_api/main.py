"""Builds the FastAPI app: routers + error handlers + the storage to use.

    HTTP request -> uvicorn (server) -> FastAPI app -> router -> service -> repository -> PostgreSQL
                                           ↑
                     any error -> problems.py -> application/problem+json

create_app() has no side effects at import time; app.py calls it for the real server.
Tests call create_app(storage=...) to get a fresh app with the storage they want.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from expense_api.api import budgets, reports, system, transactions
from expense_api.api.deps import Services
from expense_api.api.problems import install_problem_handlers
from expense_api.config import Settings
from expense_api.db import make_engine
from expense_api.repository import Storage, memory_storage
from expense_api.sql_repository import postgres_storage

DESCRIPTION = """
Track income and expenses over HTTP. Same rules as the Project 1 Expense Tracker:
separate income and expense categories, and money as exact decimals
(send `"amount": "125.50"`; responses also give `amount_paise`, an integer).

Every error uses one shape, `application/problem+json` (RFC 9457):
`type`, `title`, `status`, `detail`, and `errors` for invalid fields.
"""


def build_storage(settings: Settings) -> tuple[Storage, Callable[[], None]]:
    """(storage, cleanup). Cleanup closes the database connection pool on shutdown."""
    if settings.expense_api_storage == "memory":
        return memory_storage(), lambda: None
    engine = make_engine(settings.database_url())
    # expire_on_commit=False: row objects stay readable after COMMIT (we convert them after)
    return postgres_storage(sessionmaker(engine, expire_on_commit=False)), engine.dispose


def create_app(storage: Storage | None = None, settings: Settings | None = None) -> FastAPI:
    cleanup: Callable[[], None] = lambda: None  # noqa: E731
    if storage is None:
        storage, cleanup = build_storage(settings or Settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield  # the server runs here
        cleanup()  # on shutdown: close pooled database connections

    app = FastAPI(title="Expense API", version="0.3.0", description=DESCRIPTION, lifespan=lifespan)
    app.state.services = Services.build(storage)
    for module in (system, transactions, budgets, reports):
        app.include_router(module.router)
    install_problem_handlers(app)
    return app
