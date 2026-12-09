"""Rate limiting and retry/backoff (M3). Time is faked: these tests never sleep."""

import random
from datetime import UTC, datetime

import httpx
import pytest
from conftest import FakeSleep, make_fetcher

from web_scraper.config import Settings
from web_scraper.errors import FetchError, HttpStatusError
from web_scraper.politeness import RateLimiter, RetryPolicy, parse_retry_after

URL = "https://quotes.toscrape.com/api/quotes"


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_waits_only_the_missing_time() -> None:
    clock, sleep = FakeClock(), FakeSleep()

    def advancing_sleep(seconds: float) -> None:
        sleep(seconds)
        clock.now += seconds

    limiter = RateLimiter(1.0, {"export.arxiv.org": 3.0}, clock=clock, sleep=advancing_sleep)
    assert limiter.wait("a.com") == 0  # first call: no wait
    clock.now += 0.25
    assert limiter.wait("a.com") == pytest.approx(0.75)  # 1.0 - 0.25 already passed
    clock.now += 5
    assert limiter.wait("a.com") == 0  # enough time passed
    assert limiter.wait("export.arxiv.org") == 0  # other hosts have their own clock
    assert limiter.wait("export.arxiv.org") == pytest.approx(3.0)  # arXiv: 3 seconds
    assert sleep.calls == [pytest.approx(0.75), pytest.approx(3.0)]


def test_backoff_doubles_is_capped_and_has_bounded_jitter() -> None:
    policy = RetryPolicy(base_delay=1, max_delay=5, jitter=0.25)
    rng = random.Random(0)
    for attempt, base in [(1, 1), (2, 2), (3, 4), (4, 5), (9, 5)]:
        delay = policy.backoff(attempt, rng)
        assert base <= delay <= base * 1.25


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("30", 30.0),
        (" 5 ", 5.0),
        ("Wed, 09 Dec 2026 10:00:30 GMT", 30.0),
        ("Wed, 09 Dec 2026 09:00:00 GMT", 0.0),  # already in the past
        ("soon", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_retry_after(header: str | None, expected: float | None) -> None:
    now = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)
    assert parse_retry_after(header, now) == expected


def sequence(*responses: httpx.Response | Exception) -> tuple[list[int], object]:
    """A fake server that answers with the given responses in order."""
    calls: list[int] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return calls, handler


OK = httpx.Response(200, json={"ok": True})


def test_503_then_success_is_retried_with_backoff(settings: Settings) -> None:
    calls, handler = sequence(httpx.Response(503), httpx.Response(502), OK)
    sleep = FakeSleep()
    fetcher = make_fetcher(handler, settings, sleep)  # type: ignore[arg-type]
    assert fetcher.get_json(URL) == {"ok": True}
    assert len(calls) == 3
    assert fetcher.stats.retries == 2
    assert 1.0 <= sleep.calls[0] <= 1.25 and 2.0 <= sleep.calls[1] <= 2.5


def test_429_honours_retry_after(settings: Settings) -> None:
    calls, handler = sequence(httpx.Response(429, headers={"Retry-After": "7"}), OK)
    sleep = FakeSleep()
    fetcher = make_fetcher(handler, settings, sleep)  # type: ignore[arg-type]
    fetcher.get(URL)
    assert sleep.calls == [7.0]


def test_huge_retry_after_gives_up_instead_of_hanging(settings: Settings) -> None:
    calls, handler = sequence(httpx.Response(429, headers={"Retry-After": "3600"}), OK)
    fetcher = make_fetcher(handler, settings)  # type: ignore[arg-type]
    with pytest.raises(HttpStatusError, match="HTTP 429"):
        fetcher.get(URL)
    assert len(calls) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_errors_are_never_retried(settings: Settings, status: int) -> None:
    calls, handler = sequence(httpx.Response(status), OK)
    fetcher = make_fetcher(handler, settings)  # type: ignore[arg-type]
    with pytest.raises(HttpStatusError, match=f"HTTP {status}"):
        fetcher.get(URL)
    assert len(calls) == 1


def test_timeouts_are_retried_then_give_up(settings: Settings) -> None:
    timeout = httpx.ReadTimeout("slow")
    calls, handler = sequence(timeout, timeout, timeout, timeout, OK)
    sleep = FakeSleep()
    fetcher = make_fetcher(handler, settings, sleep)  # type: ignore[arg-type]
    with pytest.raises(FetchError, match="Timed out"):
        fetcher.get(URL)
    assert len(calls) == settings.max_attempts == 4  # 1 try + 3 retries, then stop
    assert len(sleep.calls) == 3


def test_fetcher_rate_limits_each_request(settings: Settings) -> None:
    polite = Settings(request_interval_seconds=1.0, db_path=settings.db_path)
    sleep = FakeSleep()
    fetcher = make_fetcher(lambda request: httpx.Response(200, json={}), polite, sleep)
    for _ in range(3):
        fetcher.get(URL)
    # Requests run back to back in a test, so the limiter asks to wait ~1s before #2 and #3.
    assert len(sleep.calls) == 2 and all(0.9 < s <= 1.0 for s in sleep.calls)


def test_wrong_content_type_is_a_parse_error(settings: Settings) -> None:
    fetcher = make_fetcher(lambda request: httpx.Response(200, text="<html>"), settings)
    with pytest.raises(Exception, match="Expected JSON"):
        fetcher.get_json(URL)
