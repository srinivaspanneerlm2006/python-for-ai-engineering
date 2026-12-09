"""Dependencies: FastAPI calls these and passes the results into routes.

    def get_transaction(..., user: CurrentUser, service: Transactions)
        FastAPI first runs current_user(request, token) -> 401 if not logged in,
        then get_transactions(request), then the route itself.

The services are built once in create_app() and kept on app.state.

def vs async def (the sync/async lesson, applied):
  FastAPI runs every plain `def` dependency in a worker THREAD, so it cannot block the
  event loop. The getters below only read an attribute: no waiting at all, so a thread
  hop is pure overhead. They are `async def` and run directly on the event loop.
  current_user() looks the user up in the DATABASE (blocking I/O with our sync
  SQLAlchemy), so it stays `def` and runs in a thread. `async def` + a blocking call
  inside would freeze every request (demo #4).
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


def services_of(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


async def get_services(request: Request) -> Services:
    return services_of(request)


AllServices = Annotated[Services, Depends(get_services)]

# Reads "Authorization: Bearer <token>" and tells /docs where to log in (the Authorize button).
# auto_error=False: we raise our own AuthError, so the 401 is problem+json like every error.
bearer_token = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


def current_user(
    request: Request,
    services: AllServices,
    token: Annotated[str | None, Depends(bearer_token)],
) -> UserRecord:
    user = services.auth.current_user(token)
    request.state.user_id = user.id  # for the request log line (never the email)
    return user


async def get_auth(request: Request) -> AuthService:
    return services_of(request).auth


async def get_transactions(request: Request) -> TransactionService:
    return services_of(request).transactions


async def get_budgets(request: Request) -> BudgetService:
    return services_of(request).budgets


async def get_reports(request: Request) -> ReportService:
    return services_of(request).reports


CurrentUser = Annotated[UserRecord, Depends(current_user)]
Auth = Annotated[AuthService, Depends(get_auth)]
Transactions = Annotated[TransactionService, Depends(get_transactions)]
Budgets = Annotated[BudgetService, Depends(get_budgets)]
Reports = Annotated[ReportService, Depends(get_reports)]
