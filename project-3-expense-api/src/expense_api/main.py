"""Builds the FastAPI app: routes + error handlers + the storage to use.

    HTTP request -> uvicorn (server) -> FastAPI app -> route -> service -> repository
                                           ↑
                         DomainError / NotFoundError -> JSON error with the right status

`app` is what `fastapi dev` / uvicorn run. Tests call create_app() to get a fresh,
empty app each time, so one test can never see another test's data.
"""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from expense_api.errors import DomainError, NotFoundError
from expense_api.repository import InMemoryTransactionRepository, TransactionRepository
from expense_api.routes import router
from expense_api.service import TransactionService

DESCRIPTION = """
Track income and expenses over HTTP. Same rules as the Project 1 Expense Tracker:
separate income and expense categories, and money as exact decimals
(send `"amount": "125.50"`; responses also give `amount_paise`, an integer).
"""


def create_app(repository: TransactionRepository | None = None) -> FastAPI:
    app = FastAPI(title="Expense API", version="0.1.0", description=DESCRIPTION)
    app.state.service = TransactionService(repository or InMemoryTransactionRepository())
    app.include_router(router)

    @app.exception_handler(NotFoundError)
    def not_found(request: Request, error: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=status.HTTP_404_NOT_FOUND)

    @app.exception_handler(DomainError)
    def broken_rule(request: Request, error: DomainError) -> JSONResponse:
        return JSONResponse(
            {"detail": str(error)}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        )

    return app


app = create_app()
