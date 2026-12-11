"""Settings from the environment / .env (git-ignored). Secrets are SecretStr: printing
the settings or an error shows '**********', never the value."""

from decimal import Decimal
from pathlib import Path
from typing import Annotated

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

MONOREPO = Path(__file__).resolve().parents[3]  # src/automation/config.py -> repo root


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The Project 3 Expense API the agent works on, and the account it logs in with.
    # Use a separate account for the agent, so its actions are easy to tell apart.
    expense_api_url: str = "http://127.0.0.1:8080"
    expense_api_email: str | None = None
    expense_api_password: SecretStr | None = None
    expense_api_timeout_seconds: float = Field(10, gt=0, le=120)

    # M2 the agent's model: Gemini (same key as Project 4). Model ids change: check the
    # Gemini models page. The SDK retries 429/5xx itself (max_retries).
    gemini_api_key: SecretStr | None = None
    agent_model: str = "gemini-3.8-flash"
    agent_max_steps: int = Field(8, ge=1, le=30)  # model calls per question
    agent_timeout_seconds: float = Field(60, gt=0, le=600)
    agent_max_retries: int = Field(3, ge=0, le=10)
    # Free tier: a few requests per minute per model (5 for gemini-3.8-flash). Set it and
    # calls wait their turn instead of failing with 429. Empty = no pacing (paid tier).
    gemini_requests_per_minute: float | None = Field(None, gt=0, le=10_000)

    # M3 conversations and waiting approvals are saved in PostgreSQL (LangGraph's
    # checkpointer), in this project's own container: docker compose up -d (port 5436).
    postgres_user: str = "automation"
    postgres_password: SecretStr | None = None
    postgres_db: str = "automation"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5436

    # M4 Telegram: the token from @BotFather, and who may use the bot (numeric user ids,
    # comma separated: the bot tells a stranger their id, so you can find your own).
    telegram_bot_token: SecretStr | None = None
    telegram_allowed_user_ids: Annotated[frozenset[int], NoDecode] = frozenset()
    telegram_poll_seconds: int = Field(30, ge=1, le=50)  # long polling wait

    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _id_list(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(int(part) for part in value.replace(" ", "").split(",") if part)
        return value

    # M5 weekly research digest: Project 2 scrapes arXiv, Project 4 ingests, we summarize.
    # The projects are run as their own commands (subprocess), each with its own .env.
    project2_dir: Path = MONOREPO / "project-2-web-scraper"
    project4_dir: Path = MONOREPO / "project-4-doc-assistant"
    digest_topics: Annotated[tuple[str, ...], NoDecode] = ("retrieval augmented generation",)
    digest_papers_per_topic: int = Field(20, ge=1, le=100)  # what Project 2 fetches
    digest_max_papers: int = Field(8, ge=1, le=30)  # what the digest shows
    digest_step_timeout_seconds: float = Field(900, gt=0)

    @field_validator("digest_topics", mode="before")
    @classmethod
    def _topic_list(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(t.strip() for t in value.split(",") if t.strip())
        return value

    @property
    def scraper_db(self) -> Path:
        return self.project2_dir / "data" / "scraper.db"

    # M6 cost: current USD prices per 1M tokens for AGENT_MODEL (check the Gemini pricing
    # page); unset = `automation usage` shows tokens only.
    price_input_per_m: Decimal | None = Field(None, ge=0)
    price_output_per_m: Decimal | None = Field(None, ge=0)

    def conninfo(self, database: str | None = None) -> str:
        """libpq connection string; make_conninfo quotes the password safely."""
        if self.postgres_password is None:
            raise RuntimeError("POSTGRES_PASSWORD is not set: put it in .env (see .env.example).")
        return make_conninfo(
            host=self.postgres_host, port=self.postgres_port, user=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            dbname=database or self.postgres_db,
        )  # fmt: skip

    @field_validator(
        "expense_api_email",
        "expense_api_password",
        "gemini_api_key",
        "postgres_password",
        "telegram_bot_token",
        "price_input_per_m",
        "gemini_requests_per_minute",
        "price_output_per_m",
        mode="before",
    )
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        return None if value == "" else value
