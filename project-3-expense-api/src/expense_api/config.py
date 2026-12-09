"""Settings from environment variables (and the git-ignored .env file).

Why not write the password in the code? Code goes to GitHub; anyone could read it.
The rule (12-factor apps): code is public, CONFIG (passwords, hosts, ports) comes from
the environment. pydantic-settings reads environment variables, falls back to .env,
and validates the types, exactly like a Pydantic model.

    .env (this laptop)              Settings()
    POSTGRES_USER=expense     ->    postgres_user = "expense"
    POSTGRES_PORT=5434        ->    postgres_port = 5434 (int, checked)
    POSTGRES_PASSWORD=...     ->    postgres_password = SecretStr('**********')
    JWT_SECRET=...            ->    jwt_secret = SecretStr('**********')   (M4: signs login tokens)
    LOG_FORMAT=json           ->    log_format = "json"                     (M5)
    CORS_ORIGINS=http://localhost:5173,https://app.example.com  -> a list   (M5)
"""

import re
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]+(:\d{1,5})?")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "postgres": the Docker database.  "memory": no database, data lost on restart.
    expense_api_storage: Literal["postgres", "memory"] = "postgres"

    postgres_user: str = "expense"
    # SecretStr: printing settings or an error shows '**********', never the password.
    postgres_password: SecretStr | None = None
    postgres_db: str = "expense"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5434

    # M4 login tokens. The secret SIGNS every token: whoever knows it can make a token for
    # any user. Long and random (python -c "import secrets; print(secrets.token_urlsafe(48))"),
    # only in .env / the environment, never in code. min_length: "secret" is not a secret.
    jwt_secret: SecretStr | None = Field(None, min_length=32)
    access_token_minutes: int = Field(30, ge=1, le=24 * 60)

    # M5 logging: text for reading on a laptop, json for log tools in production.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"

    # M5 CORS: web pages on these origins may call the API from the browser.
    # Empty (the default) = no cross-origin browser access at all.
    # NoDecode: read "a,b" as plain text (we split it), not as JSON.
    cors_origins: Annotated[list[str], NoDecode] = []

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def check_origins(cls, origins: list[str]) -> list[str]:
        """An origin is scheme + host (+ port), nothing else: https://app.example.com
        "*" (everyone) is refused on purpose; list the real front-ends instead."""
        for origin in origins:
            if not ORIGIN.fullmatch(origin):
                raise ValueError(
                    f"{origin!r} is not an origin like https://app.example.com or "
                    "http://localhost:5173 (no path, no trailing slash, no '*')"
                )
        return origins

    def database_url(self, database: str | None = None) -> URL:
        """postgresql+psycopg://expense:***@127.0.0.1:5434/expense

        URL.create escapes special characters in the password for us.
        `database` lets tests use a separate database (expense_test).
        """
        if self.postgres_password is None:
            raise RuntimeError(
                "POSTGRES_PASSWORD is not set. Copy .env.example to .env and set it, "
                "or use EXPENSE_API_STORAGE=memory."
            )
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=database or self.postgres_db,
        )
