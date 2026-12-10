"""Settings from the environment / .env (git-ignored). Secrets are SecretStr: printing
the settings or an error shows '**********', never the value."""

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

    @field_validator("expense_api_email", "expense_api_password", mode="before")
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        return None if value == "" else value
