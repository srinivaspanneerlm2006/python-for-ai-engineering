"""Rate limiting: the token bucket on a fake clock, and the 429 through the API."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from doc_assistant.api import limits
from doc_assistant.api.app import create_app
from doc_assistant.api.deps import Services
from doc_assistant.api.limits import RateLimiter, retry_after
from doc_assistant.embeddings import FakeEmbedder
from doc_assistant.llm import FakeLLM


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_burst_then_steady_rate() -> None:
    clock = Clock()
    limiter = RateLimiter(per_minute=3, clock=clock)  # 1 token every 20 s
    assert [limiter.take("a") for _ in range(3)] == [0, 0, 0]  # a burst up to the size
    assert limiter.take("a") == pytest.approx(20)
    clock.now += 10
    assert limiter.take("a") == pytest.approx(10)  # half a token back, not enough yet
    clock.now += 10
    assert limiter.take("a") == 0
    assert limiter.take("b") == 0  # every client has its own bucket


def test_bucket_never_holds_more_than_its_size() -> None:
    clock = Clock()
    limiter = RateLimiter(per_minute=2, clock=clock)
    clock.now += 3600  # an idle hour does not save up 120 requests
    assert [limiter.take("a") == 0 for _ in range(3)] == [True, True, False]


def test_memory_stays_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_CLIENTS", 10)
    clock = Clock()
    limiter = RateLimiter(per_minute=60, clock=clock)
    for n in range(50):
        limiter.take(f"client-{n}")
        clock.now += 0.01
    assert len(limiter.buckets) <= 10


def test_retry_after_is_whole_seconds() -> None:
    assert (retry_after(0.2), retry_after(19.1), retry_after(20.0)) == ("1", "20", "20")
    with pytest.raises(ValueError):
        RateLimiter(0)


def test_api_answers_429_with_retry_after() -> None:
    engine = create_engine("postgresql+psycopg://x:y@127.0.0.1:1/none")
    services = Services(sessionmaker(engine), FakeEmbedder(), FakeLLM(),
                        limiter=RateLimiter(per_minute=2))  # fmt: skip
    client = TestClient(create_app(services), raise_server_exceptions=False)
    body = {"question": "x"}
    # The first two pass the limiter (then fail at the unreachable database: 503).
    assert [client.post("/ask", json=body).status_code for _ in range(2)] == [503, 503]
    limited = client.post("/search", json=body)  # the budget is shared by the costly routes
    assert limited.status_code == 429
    assert limited.json()["type"] == "/problems/rate-limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 30
    assert client.get("/documents").status_code == 503  # free routes are not limited
