"""Builds the FastAPI app.

    browser / curl ─▶ uvicorn ─▶ middleware ─▶ routes ─▶ the same Retriever / Assistant /
                                                          Ingestor the CLI uses ─▶ PostgreSQL
Run:  uv run doc-assistant serve          (http://127.0.0.1:8000, docs at /docs)

create_app() does nothing at import time. With no `services` it connects on startup
(lifespan) using Settings; tests pass their own Services (test database, fake models).
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker

from doc_assistant.api import middleware, routes
from doc_assistant.api.deps import Services
from doc_assistant.api.problems import install_problem_handlers
from doc_assistant.config import Settings
from doc_assistant.db import make_engine
from doc_assistant.embeddings import Embedder
from doc_assistant.llm import LLM
from doc_assistant.services import build_embedder, build_llm

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"

DESCRIPTION = """
Ask questions about your documents (arXiv papers + your own files) and get answers with
**checked citations**. `status` in every answer says how far to trust it:
`answered` (every citation points to a real source), `unsupported` (no valid citation),
`not_found` (the documents do not contain the answer).

Errors use one shape, `application/problem+json` (RFC 9457).
"""


def build_services(settings: Settings) -> tuple[Services, object]:
    """(services, engine). A missing Gemini key is not fatal: it becomes a 'problem'."""
    engine = make_engine(settings.database_url())
    problems: list[str] = []
    embedder: Embedder | None = None
    llm: LLM | None = None
    try:
        embedder = build_embedder(settings)
    except RuntimeError as error:
        problems.append(str(error))
    try:
        llm = build_llm(settings)
    except RuntimeError as error:
        if str(error) not in problems:
            problems.append(str(error))
    for problem in problems:
        logger.warning("%s", problem)
    sessions = sessionmaker(engine, expire_on_commit=False)
    return Services(sessions, embedder, llm, settings.answer_k, settings.api_token,
                    problems), engine  # fmt: skip


def create_app(services: Services | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is not None:
            app.state.services = services
            yield
            return
        built, engine = build_services(Settings())
        app.state.services = built
        try:
            yield
        finally:
            engine.dispose()  # type: ignore[attr-defined]

    app = FastAPI(title="Document Assistant", version="0.5.0", description=DESCRIPTION,
                  lifespan=lifespan)  # fmt: skip
    if services is not None:
        app.state.services = services
    install_problem_handlers(app)
    app.middleware("http")(middleware.handle)
    app.include_router(routes.public)
    app.include_router(routes.router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app
