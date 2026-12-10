"""Settings from environment variables / .env (never hard-coded secrets).

    POSTGRES_PASSWORD=...   -> postgres_password = SecretStr('**********')
    GEMINI_API_KEY=...      -> gemini_api_key    = SecretStr('**********')
    EMBEDDER=fake           -> embedder = "fake" (offline, free; for trying things)
    LLM=fake                -> llm = "fake"      (offline answers, no key)

SecretStr: printing settings or logging them shows '**********', never the key.
"""

from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

# The vector size is part of the DATABASE SCHEMA (vector(768) column). Changing it means
# a migration and re-embedding everything, so it is a constant, not a setting.
EMBEDDING_DIM = 768


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str = "docs"
    postgres_password: SecretStr | None = None
    postgres_db: str = "docs"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5435

    gemini_api_key: SecretStr | None = None
    embedder: Literal["gemini", "fake"] = "gemini"
    embedding_model: str = "gemini-embedding-2"
    # Texts per API request. Each text is wrapped in its own Content (see embeddings.py).
    embed_batch_size: int = Field(50, ge=1, le=250)

    # M4 answers. Model ids change often: check the Gemini models page, then set it here.
    llm: Literal["gemini", "fake"] = "gemini"
    generation_model: str = "gemini-3.8-flash"
    answer_k: int = Field(5, ge=1, le=20)  # chunks shown to the model per question

    # M6 Gemini reliability. Attempts include the first call: 4 = up to 3 retries, waiting
    # about 1 s, 2 s, 4 s (+ random jitter) on 408/429/5xx and network errors.
    gemini_attempts: int = Field(4, ge=1, le=10)
    gemini_timeout_seconds: float = Field(60, gt=0, le=600)

    # Prices in USD per 1 million tokens, for `doc-assistant usage`. Not built in: they
    # change and differ by model and tier. Copy them from the Gemini pricing page.
    price_input_per_million: float | None = Field(None, ge=0)
    price_output_per_million: float | None = Field(None, ge=0)
    price_embedding_per_million: float | None = Field(None, ge=0)

    # M5 API. With API_TOKEN set, every route except / and /health needs
    # "Authorization: Bearer <token>". Without it, keep the server on 127.0.0.1.
    api_token: SecretStr | None = None
    # M6: requests per minute per client for routes that call Gemini (ask, search, upload).
    # 0 = no limit.
    rate_limit_per_minute: int = Field(20, ge=0, le=10_000)

    @field_validator(
        "postgres_password",
        "gemini_api_key",
        "api_token",
        "price_input_per_million",
        "price_output_per_million",
        "price_embedding_per_million",
        mode="before",
    )
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        """`GEMINI_API_KEY=` (empty, as in .env.example) means "not set", not a blank key."""
        return None if isinstance(value, str) and not value.strip() else value

    def database_url(self, database: str | None = None) -> URL:
        if self.postgres_password is None:
            raise RuntimeError("POSTGRES_PASSWORD is not set. Copy .env.example to .env.")
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=database or self.postgres_db,
        )
