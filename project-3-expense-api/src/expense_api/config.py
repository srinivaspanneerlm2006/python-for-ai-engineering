"""Settings from environment variables (and the git-ignored .env file).

Why not write the password in the code? Code goes to GitHub; anyone could read it.
The rule (12-factor apps): code is public, CONFIG (passwords, hosts, ports) comes from
the environment. pydantic-settings reads environment variables, falls back to .env,
and validates the types, exactly like a Pydantic model.

    .env (this laptop)              Settings()
    POSTGRES_USER=expense     ->    postgres_user = "expense"
    POSTGRES_PORT=5434        ->    postgres_port = 5434 (int, checked)
    POSTGRES_PASSWORD=...     ->    postgres_password = SecretStr('**********')
"""

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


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
