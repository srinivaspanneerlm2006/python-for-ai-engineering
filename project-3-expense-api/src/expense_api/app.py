"""The app the server runs (`fastapi dev`, `expense-api`). Reads settings from .env."""

from expense_api.main import create_app

app = create_app()
