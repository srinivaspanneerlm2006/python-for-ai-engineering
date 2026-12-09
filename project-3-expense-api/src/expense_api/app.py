"""The app the server runs (`fastapi dev`, `expense-api`). Reads settings from .env.

Logging is set up HERE, not in create_app(): tests build many apps and should not
reconfigure the process's logging each time.
"""

from expense_api.config import Settings
from expense_api.logging_config import configure_logging
from expense_api.main import create_app

settings = Settings()
configure_logging(settings.log_level, settings.log_format)
app = create_app(settings=settings)
