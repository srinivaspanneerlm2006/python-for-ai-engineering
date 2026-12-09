"""Dependencies: FastAPI calls these and passes the results into routes.

    def get_transaction(..., service: Transactions)   <- FastAPI calls get_transactions(request)

The services are built once in create_app() and kept on app.state.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from expense_api.repository import Storage
from expense_api.service import BudgetService, ReportService, TransactionService


@dataclass(frozen=True, slots=True)
class Services:
    storage: Storage
    transactions: TransactionService
    budgets: BudgetService
    reports: ReportService

    @classmethod
    def build(cls, storage: Storage) -> Services:
        budgets = BudgetService(storage)
        return cls(storage, TransactionService(storage.transactions), budgets,
                   ReportService(storage, budgets))  # fmt: skip


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


def get_transactions(request: Request) -> TransactionService:
    return get_services(request).transactions


def get_budgets(request: Request) -> BudgetService:
    return get_services(request).budgets


def get_reports(request: Request) -> ReportService:
    return get_services(request).reports


AllServices = Annotated[Services, Depends(get_services)]
Transactions = Annotated[TransactionService, Depends(get_transactions)]
Budgets = Annotated[BudgetService, Depends(get_budgets)]
Reports = Annotated[ReportService, Depends(get_reports)]
