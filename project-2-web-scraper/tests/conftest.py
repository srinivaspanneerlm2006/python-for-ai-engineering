"""Shared test helpers. No test here touches the real network.

httpx.MockTransport takes a function `request -> response`. The Client sends
its requests to that function instead of the internet, so tests are fast,
repeatable, and work offline (roadmap completion gate).
"""

import json
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from web_scraper.config import Settings
from web_scraper.fetching import Fetcher

FIXTURES = Path(__file__).parent / "fixtures"

Handler = Callable[[httpx.Request], httpx.Response]


def load_fixture(name: str) -> Any:
    """Real API responses saved once with curl, now replayed forever."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Test settings: no politeness waits (time is faked) and a throwaway database."""
    return Settings(
        timeout_seconds=2.0,
        request_interval_seconds=0.0,
        host_intervals=(),
        db_path=tmp_path / "test.db",
    )


class FakeSleep:
    """Records requested sleeps instead of sleeping: tests stay instant."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_fetcher(handler: Handler, settings: Settings, sleep: FakeSleep | None = None) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": settings.user_agent},
        follow_redirects=True,
    )
    return Fetcher(client, settings, sleep=sleep or FakeSleep(), rng=random.Random(42))


def route_map(routes: dict[str, tuple[int, str, str]]) -> Handler:
    """Fake site: full URL (without query) -> (status, content-type, body); 404 otherwise."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        if url not in routes:
            return httpx.Response(404, text="Not Found")
        status, content_type, body = routes[url]
        return httpx.Response(status, headers={"content-type": content_type}, text=body)

    return handler


def json_route(pages: dict[int, Any]) -> Handler:
    """A fake quotes API: answers ?page=N from the given dict, 404 otherwise."""

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        if page not in pages:
            return httpx.Response(404, text="Not Found")
        return httpx.Response(200, json=pages[page])

    return handler
