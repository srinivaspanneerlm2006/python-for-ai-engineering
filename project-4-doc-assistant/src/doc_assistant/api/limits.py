"""Rate limiting: a token bucket per client, for the routes that cost money (Gemini calls).

    bucket of N tokens (N = requests per minute), refilled at N/60 tokens per second
    request ─▶ take 1 token ─▶ allowed
                  │ empty
                  └─▶ 429 Too Many Requests + Retry-After: seconds until a token is back

Why a bucket and not "N per calendar minute": a fixed window lets 2N requests through
around the minute boundary (N at 12:00:59, N at 12:01:00); the bucket allows short bursts
up to N but never more than N per minute on average.

Limits: in memory, so per server process (2 workers = 2 buckets each), forgotten on
restart; clients are told apart by IP address, so behind a reverse proxy everyone shares
one bucket unless the proxy's real-client header is trusted. For one local or small
server that is fine; several servers would share a store such as Redis.
"""

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

MAX_CLIENTS = 10_000  # remember at most this many clients (memory stays bounded)


@dataclass
class Bucket:
    tokens: float
    updated: float


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        if per_minute < 1:
            raise ValueError("per_minute must be at least 1")
        self.capacity = float(per_minute)
        self.refill_per_second = per_minute / 60
        self.clock = clock
        self.buckets: dict[str, Bucket] = {}
        self.lock = threading.Lock()  # routes run in a thread pool: many at once

    def take(self, client: str) -> float:
        """0 if allowed (a token was taken), else the seconds to wait before retrying."""
        now = self.clock()
        with self.lock:
            bucket = self.buckets.get(client)
            if bucket is None:
                self._make_room(now)
                bucket = self.buckets[client] = Bucket(self.capacity, now)
            bucket.tokens = min(
                self.capacity, bucket.tokens + (now - bucket.updated) * self.refill_per_second
            )
            bucket.updated = now
            if bucket.tokens >= 1:
                bucket.tokens -= 1
                return 0.0
            return (1 - bucket.tokens) / self.refill_per_second

    def _make_room(self, now: float) -> None:
        """Forget clients whose bucket has refilled anyway (they lose nothing)."""
        if len(self.buckets) < MAX_CLIENTS:
            return
        full = self.capacity / self.refill_per_second  # seconds to refill from empty
        self.buckets = {k: b for k, b in self.buckets.items() if now - b.updated < full}
        if len(self.buckets) >= MAX_CLIENTS:  # still full: drop the oldest half
            oldest = sorted(self.buckets, key=lambda k: self.buckets[k].updated)
            for key in oldest[: MAX_CLIENTS // 2]:
                del self.buckets[key]


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
