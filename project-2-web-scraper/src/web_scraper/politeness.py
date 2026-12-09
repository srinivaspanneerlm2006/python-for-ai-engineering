"""Being a good guest on someone else's server: rate limiting and retries.

Rate limit: at most one request per `interval` seconds to the same host.
    t=0.0 GET page1 -> t=0.2 wants page2 -> sleeps 0.8s -> t=1.0 GET page2

Retry with exponential backoff + jitter, only for TEMPORARY failures:
    attempt 1 fails -> wait ~1s -> attempt 2 fails -> wait ~2s -> attempt 3 -> wait ~4s
    jitter = a small random extra, so many clients do not all retry at the same instant.
    If the server sends `Retry-After`, its number wins over our formula.

Permanent failures (400, 401, 403, 404, bad data) are never retried: asking
again gives the same answer and only adds load.

Time and randomness are injected (clock, sleep, rng), so tests run instantly
and give the same result every time.
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class RateLimiter:
    """Remembers when each host was last called and sleeps just long enough."""

    def __init__(
        self,
        default_interval: float,
        per_host: dict[str, float] | None = None,
        *,
        # monotonic(): a clock that never jumps back when the PC's time is changed
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.default_interval = default_interval
        self.per_host = per_host or {}
        self._clock = clock
        self._sleep = sleep
        self._last_call: dict[str, float] = {}

    def interval_for(self, host: str) -> float:
        return self.per_host.get(host, self.default_interval)

    def wait(self, host: str) -> float:
        """Block until `host` may be called again. Returns the seconds slept."""
        slept = 0.0
        last = self._last_call.get(host)
        if last is not None:
            slept = max(0.0, last + self.interval_for(host) - self._clock())
            if slept > 0:
                self._sleep(slept)
        self._last_call[host] = self._clock()
        return slept


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 4  # 1 try + 3 retries
    base_delay: float = 1.0
    max_delay: float = 60.0
    jitter: float = 0.25  # up to +25% random extra

    def backoff(self, attempt: int, rng: random.Random) -> float:
        """Delay after failed `attempt` (1-based): 1, 2, 4, 8 ... seconds, capped, plus jitter."""
        delay: float = min(self.max_delay, self.base_delay * 2.0 ** (attempt - 1))
        extra: float = rng.uniform(0, delay * self.jitter)
        return delay + extra


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """`Retry-After: 30` or `Retry-After: Wed, 09 Dec 2026 10:00:00 GMT` -> seconds to wait."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None  # unreadable header: fall back to our own backoff
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())
