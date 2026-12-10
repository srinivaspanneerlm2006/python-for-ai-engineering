"""Builds the FastAPI app: routers + error handlers + the storage to use.

    HTTP request -> uvicorn (server) -> FastAPI app -> router -> service -> repository -> PostgreSQL
                                           ↑
                     any error -> problems.py -> application/problem+json

create_app() has no side effects at import time; app.py calls it for the real server.
Tests call create_app(storage=...) to get a fresh app with the storage they want.
"""

import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pwdlib import PasswordHash
from sqlalchemy.orm import sessionmaker

from expense_api.api import auth, budgets, reports, system, transactions
from expense_api.api.deps import Services
from expense_api.api.middleware import log_requests
from expense_api.api.problems import install_problem_handlers
from expense_api.config import Settings
from expense_api.db import make_engine
from expense_api.repository import Storage, memory_storage
from expense_api.security import TokenService, default_password_hasher
from expense_api.service import AuthService
from expense_api.sql_repository import postgres_storage

logger = logging.getLogger(__name__)

DESCRIPTION = """
Track income and expenses over HTTP. Same rules as the Project 1 Expense Tracker:
separate income and expense categories, and money as exact decimals
(send `"amount": "125.50"`; responses also give `amount_paise`, an integer).

Every error uses one shape, `application/problem+json` (RFC 9457):
`type`, `title`, `status`, `detail`, and `errors` for invalid fields.

**Login:** register at `POST /auth/register`, then press **Authorize** (top right) and log
in with your email as the username. Every transaction, budget and summary belongs to the
logged-in user; nobody else can see or change it.
"""


def build_storage(settings: Settings) -> tuple[Storage, Callable[[], None]]:
    """(storage, cleanup). Cleanup closes the database connection pool on shutdown."""
    if settings.expense_api_storage == "memory":
        return memory_storage(), lambda: None
    engine = make_engine(settings.database_url())
    # expire_on_commit=False: row objects stay readable after COMMIT (we convert them after)
    return postgres_storage(sessionmaker(engine, expire_on_commit=False)), engine.dispose


def jwt_secret(settings: Settings, storage: Storage) -> str:
    """The token signing secret. Required with PostgreSQL: a random one per start would log
    everyone out on every restart, and with several server processes each would reject the
    others' tokens. With memory storage all data vanishes on restart anyway, so a random
    secret is harmless and lets `EXPENSE_API_STORAGE=memory` run with no setup."""
    if settings.jwt_secret is not None:
        return settings.jwt_secret.get_secret_value()
    if storage.name == "memory":
        logger.warning("JWT_SECRET is not set: using a random one (logins end on restart)")
        return secrets.token_urlsafe(48)
    raise RuntimeError(
        "JWT_SECRET is not set. Add it to .env (see .env.example), or use "
        "EXPENSE_API_STORAGE=memory."
    )


def build_services(
    storage: Storage, settings: Settings, password_hasher: PasswordHash | None = None
) -> Services:
    """Every service the routes use, wired to one storage. Routes find them on app.state,
    so tests can give one app a fresh, empty storage before each test."""
    tokens = TokenService(jwt_secret(settings, storage), settings.access_token_minutes)
    auth_service = AuthService(storage, password_hasher or default_password_hasher(), tokens)
    return Services.build(storage, auth_service)


def create_app(
    storage: Storage | None = None,
    settings: Settings | None = None,
    password_hasher: PasswordHash | None = None,
) -> FastAPI:
    """password_hasher: tests pass a light Argon2 so 200 sign-ups take seconds, not minutes."""
    settings = settings or Settings()
    cleanup: Callable[[], None] = lambda: None  # noqa: E731
    if storage is None:
        storage, cleanup = build_storage(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield  # the server runs here
        cleanup()  # on shutdown: close pooled database connections

    app = FastAPI(title="Expense API", version="1.0.0", description=DESCRIPTION, lifespan=lifespan)
    app.state.services = build_services(storage, settings, password_hasher)
    for module in (system, auth, transactions, budgets, reports):
        app.include_router(module.router)
    install_problem_handlers(app)
    # Middleware added LAST runs FIRST (outermost): CORS wraps the request logger.
    app.middleware("http")(log_requests)
    if settings.cors_origins:
        add_cors(app, settings.cors_origins)
    return app


def add_cors(app: FastAPI, origins: list[str]) -> None:
    """Let web pages on `origins` call this API from the browser.

    The BROWSER enforces CORS, not the server: a page on evil.example cannot read our
    responses unless we name it here. Scripts, phones and curl ignore CORS entirely,
    so this is not a login system; JWT still protects the data.
    allow_credentials=False: we use Bearer tokens, not cookies.
    """
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["Location", "X-Request-ID"],  # readable by the page's JavaScript
        max_age=600,  # the browser may cache the preflight answer for 10 minutes
    )
