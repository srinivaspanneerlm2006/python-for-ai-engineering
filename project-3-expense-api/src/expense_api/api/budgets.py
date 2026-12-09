"""/budgets: one spending limit per expense category per month.

    PUT     /budgets/2026-12/food  {"limit": "3000"}   201 created / 200 replaced
    GET     /budgets?month=2026-12                     200 with spent / remaining / exceeded
    DELETE  /budgets/2026-12/food                      204 (404 if there was none)

Why PUT and not POST? The client names the exact thing ("food in 2026-12"), and
sending the same PUT twice leaves the same result: PUT is idempotent, POST is not.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from expense_api.api.deps import Budgets, CurrentUser
from expense_api.api.problems import NOT_FOUND, PROBLEM_RESPONSES, UNAUTHORIZED
from expense_api.domain import Category
from expense_api.schemas import BudgetIn, BudgetOut, Month

router = APIRouter(prefix="/budgets", tags=["budgets"], responses=PROBLEM_RESPONSES | UNAUTHORIZED)
MonthPath = Annotated[Month, Path()]


@router.get("")
def list_budgets(
    user: CurrentUser,
    service: Budgets,
    month: Annotated[Month | None, Query()] = None,
) -> list[BudgetOut]:
    """Budgets of one month (default: this month) with how much is already spent."""
    return service.for_month(user.id, month)


@router.put("/{month}/{category}", responses={201: {"model": BudgetOut}})
def put_budget(
    month: MonthPath,
    category: Category,
    body: BudgetIn,
    user: CurrentUser,
    service: Budgets,
    response: Response,
) -> BudgetOut:
    budget, created = service.put(user.id, month, category, body)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return budget


@router.delete("/{month}/{category}", status_code=status.HTTP_204_NO_CONTENT, responses=NOT_FOUND)
def delete_budget(
    month: MonthPath, category: Category, user: CurrentUser, service: Budgets
) -> None:
    service.delete(user.id, month, category)
