"""Dependencies: FastAPI calls these and passes the results into routes.

    def get_transaction(..., user: CurrentUser, service: Transactions)
        FastAPI first runs current_user(request, token) -> 401 if not logged in,
        then get_transactions(request), then the route itself.

The services are built once in create_app() and kept on app.state.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer

from expense_api.repository import Storage, UserRecord
from expense_api.service import AuthService, BudgetService, ReportService, TransactionService


@dataclass(frozen=True, slots=True)
class Services:
    storage: Storage
    auth: AuthService
    transactions: TransactionService
    budgets: BudgetService
    reports: ReportService

    @classmethod
    def build(cls, storage: Storage, auth: AuthService) -> Services:
        budgets = BudgetService(storage)
        return cls(storage, auth, TransactionService(storage.transactions), budgets,
                   ReportService(storage, budgets))  # fmt: skip


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


AllServices = Annotated[Services, Depends(get_services)]

# Reads "Authorization: Bearer <token>" and tells /docs where to log in (the Authorize button).
# auto_error=False: we raise our own AuthError, so the 401 is problem+json like every error.
bearer_token = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


def current_user(
    services: AllServices, token: Annotated[str | None, Depends(bearer_token)]
) -> UserRecord:
    return services.auth.current_user(token)


def get_auth(request: Request) -> AuthService:
    return get_services(request).auth


def get_transactions(request: Request) -> TransactionService:
    return get_services(request).transactions


def get_budgets(request: Request) -> BudgetService:
    return get_services(request).budgets


def get_reports(request: Request) -> ReportService:
    return get_services(request).reports


CurrentUser = Annotated[UserRecord, Depends(current_user)]
Auth = Annotated[AuthService, Depends(get_auth)]
Transactions = Annotated[TransactionService, Depends(get_transactions)]
Budgets = Annotated[BudgetService, Depends(get_budgets)]
Reports = Annotated[ReportService, Depends(get_reports)]
