"""What the routes need, found on app.state (so tests can give an app fake parts).

The embedder and the LLM may be MISSING (no GEMINI_API_KEY yet): the server still starts,
/health says what is missing, documents can be listed and deleted, and only the routes
that need a model answer 503 with the reason.
"""

import secrets
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.api.limits import RateLimiter, retry_after
from doc_assistant.api.problems import ApiError
from doc_assistant.embeddings import Embedder
from doc_assistant.llm import LLM


@dataclass
class Services:
    sessions: sessionmaker[Session]
    embedder: Embedder | None
    llm: LLM | None
    answer_k: int = 5
    api_token: SecretStr | None = None
    problems: list[str] = field(default_factory=list)
    limiter: RateLimiter | None = None


def services(request: Request) -> Services:
    found: Services = request.app.state.services
    return found


ServicesDep = Annotated[Services, Depends(services)]


def embedder(s: ServicesDep) -> Embedder:
    if s.embedder is None:
        raise _unavailable(s, "Search needs the embedder")
    return s.embedder


def llm(s: ServicesDep) -> LLM:
    if s.llm is None:
        raise _unavailable(s, "Answers need the language model")
    return s.llm


def _unavailable(s: Services, what: str) -> ApiError:
    reason = "; ".join(s.problems) or "it is not configured"
    return ApiError(503, "/problems/model-unavailable", "Model not available",
                    f"{what}, but {reason}.")  # fmt: skip


bearer = HTTPBearer(auto_error=False, description="Only when the server sets API_TOKEN")


def require_token(
    s: ServicesDep, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> None:
    """No API_TOKEN configured: open (local use). Configured: a matching Bearer token.
    compare_digest takes the same time for every wrong token, so timing gives nothing away."""
    if s.api_token is None:
        return
    expected = s.api_token.get_secret_value().encode()
    sent = credentials.credentials.encode() if credentials else b""
    if not secrets.compare_digest(sent, expected):
        raise ApiError(401, "/problems/unauthorized", "Authentication required",
                       "Send the API token: Authorization: Bearer <token>.",
                       headers={"WWW-Authenticate": "Bearer"})  # fmt: skip


def rate_limited(s: ServicesDep, request: Request) -> None:
    """For routes that call Gemini: each costs money and quota, so each client gets a
    budget (see limits.py). Runs after the token check: strangers are refused first."""
    if s.limiter is None:
        return
    client = request.client.host if request.client else "unknown"
    wait = s.limiter.take(client)
    if wait:
        raise ApiError(429, "/problems/rate-limited", "Too many requests",
                       f"Slow down: try again in {retry_after(wait)} s.",
                       headers={"Retry-After": retry_after(wait)})  # fmt: skip


EmbedderDep = Annotated[Embedder, Depends(embedder)]
LLMDep = Annotated[LLM, Depends(llm)]
