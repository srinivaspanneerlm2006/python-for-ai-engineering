"""Expense API (Project 3). Run with `uv run fastapi dev` or `uv run expense-api`."""


def main() -> None:
    import uvicorn

    # 127.0.0.1: only this computer can connect. The Docker image runs uvicorn itself
    # on 0.0.0.0 inside the container (see Dockerfile); compose keeps it on 127.0.0.1.
    uvicorn.run("expense_api.app:app", host="127.0.0.1", port=8000)
