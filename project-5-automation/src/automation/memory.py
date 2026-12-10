"""Where conversations live: LangGraph's PostgreSQL checkpointer.

After EVERY step of the graph, the checkpointer saves the whole state of that thread
(messages, steps, decisions, and which interrupt is waiting). That gives three things:
  * memory     the next question in a thread sees the earlier ones
  * pausing    an approval can wait for hours; nothing is held in RAM
  * restarts   a new process (or the bot after a crash) continues from the last save

`setup()` creates LangGraph's own tables (it keeps its own migrations; they are not in
any Alembic history of ours). Running it every time is safe: it only adds what is missing.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from automation.config import Settings


@contextmanager
def checkpointer(settings: Settings, database: str | None = None) -> Iterator[PostgresSaver]:
    with PostgresSaver.from_conn_string(settings.conninfo(database)) as saver:
        saver.setup()
        yield saver
