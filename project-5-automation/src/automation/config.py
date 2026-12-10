"""Settings from the environment / .env (git-ignored). Secrets are SecretStr: printing
the settings or an error shows '**********', never the value."""

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # M3 conversations and waiting approvals are saved in PostgreSQL (LangGraph's
    # checkpointer), in this project's own container: docker compose up -d (port 5436).
    postgres_user: str = "automation"
    postgres_password: SecretStr | None = None
    postgres_db: str = "automation"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5436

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
        mode="before",
    )
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        return None if value == "" else value
