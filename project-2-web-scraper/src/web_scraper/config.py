"""Settings for talking to websites, in one place.

Nothing here is secret. A frozen dataclass means a function cannot change
the settings by accident halfway through a run.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

PROJECT_URL = "https://github.com/srinivaspanneerlm2006/python-for-ai-engineering"


@dataclass(frozen=True, slots=True)
class Settings:
    # A clear User-Agent tells the site owner who is calling and how to learn more.
    user_agent: str = f"web-scraper-learning/0.1 (+{PROJECT_URL})"
    # Seconds. Without a timeout, one stuck server can hang the program forever.
    # arXiv's search API can take several seconds, so 20s rather than 10s.
    timeout_seconds: float = 20.0
    # Allowlist: only these hosts are ever fetched.
    #   quotes/books.toscrape.com: practice sites built for scraping
    #   export.arxiv.org: arXiv's official public API (terms: max 1 request per 3 seconds)
    allowed_hosts: frozenset[str] = field(
        default_factory=lambda: frozenset(
            {"quotes.toscrape.com", "books.toscrape.com", "export.arxiv.org"}
        )
    )
    # Politeness: minimum seconds between two requests to the same host.
    request_interval_seconds: float = 1.0
    # arXiv's API terms ask for at most one request every 3 seconds.
    host_intervals: tuple[tuple[str, float], ...] = (("export.arxiv.org", 3.0),)
    # 1 try + up to 3 retries for temporary failures (timeouts, 429, 5xx).
    max_attempts: int = 4
    # Where `scrape` stores records (SQLite). data/ is git-ignored via *.db.
    db_path: Path = Path("data/scraper.db")

    def __post_init__(self) -> None:
        # Fail at start-up with a clear message, not halfway through a run.
        if self.timeout_seconds <= 0:
            raise ValueError("timeout must be more than 0 seconds")
        if self.request_interval_seconds < 0:
            raise ValueError("request interval must be 0 or more seconds")
        if not 1 <= self.max_attempts <= 10:
            raise ValueError("max attempts must be between 1 and 10")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Defaults, overridden by environment variables (12-factor style config):

        WEB_SCRAPER_DB=/tmp/x.db  WEB_SCRAPER_TIMEOUT=30  WEB_SCRAPER_INTERVAL=2
        WEB_SCRAPER_MAX_ATTEMPTS=3

        The allowlist and arXiv's 3-second rule are deliberately NOT configurable.
        """
        env = os.environ if env is None else env
        settings = cls()
        try:
            if "WEB_SCRAPER_DB" in env:
                settings = replace(settings, db_path=Path(env["WEB_SCRAPER_DB"]))
            if "WEB_SCRAPER_TIMEOUT" in env:
                settings = replace(settings, timeout_seconds=float(env["WEB_SCRAPER_TIMEOUT"]))
            if "WEB_SCRAPER_INTERVAL" in env:
                interval = float(env["WEB_SCRAPER_INTERVAL"])
                settings = replace(settings, request_interval_seconds=interval)
            if "WEB_SCRAPER_MAX_ATTEMPTS" in env:
                settings = replace(settings, max_attempts=int(env["WEB_SCRAPER_MAX_ATTEMPTS"]))
        except ValueError as error:
            raise ValueError(f"bad WEB_SCRAPER_* environment variable: {error}") from None
        return settings
