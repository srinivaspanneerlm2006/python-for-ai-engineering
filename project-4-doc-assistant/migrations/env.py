"""Alembic runs this for every command (upgrade, downgrade, revision --autogenerate).

Where does the database URL come from? Settings (.env / environment), never alembic.ini,
so no password is ever written into a file that goes to GitHub.
Tests point Alembic at their own database:  alembic -x db=docs_test upgrade head
"""

from alembic import context
from sqlalchemy import engine_from_config, pool

from doc_assistant.config import Settings
from doc_assistant.db import Base

config = context.config
# What the tables SHOULD look like; autogenerate compares this with the real database.
target_metadata = Base.metadata


def database_url() -> str:
    database = context.get_x_argument(as_dictionary=True).get("db")
    url = Settings().database_url(database)
    return url.render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        {"sqlalchemy.url": database_url()}, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        # PostgreSQL can undo CREATE TABLE too: a failed migration leaves no half-made tables
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
