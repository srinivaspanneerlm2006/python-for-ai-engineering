"""Expense API (Project 3). Run with `uv run fastapi dev` or `uv run expense-api`."""


def main() -> None:
    import uvicorn

    # 127.0.0.1: only this computer can connect (no login exists until M4).
    uvicorn.run("expense_api.main:app", host="127.0.0.1", port=8000)
