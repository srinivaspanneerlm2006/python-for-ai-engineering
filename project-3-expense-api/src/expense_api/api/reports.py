"""GET /summary: one month at a glance."""

from typing import Annotated

from fastapi import APIRouter, Query

from expense_api.api.deps import CurrentUser, Reports
from expense_api.api.problems import PROBLEM_RESPONSES, UNAUTHORIZED
from expense_api.schemas import Month, MonthSummary

router = APIRouter(tags=["reports"], responses=PROBLEM_RESPONSES | UNAUTHORIZED)


@router.get("/summary")
def month_summary(
    user: CurrentUser,
    service: Reports,
    month: Annotated[Month | None, Query()] = None,
) -> MonthSummary:
    """Income, expense, balance, totals per category and budget status for one month
    (default: this month)."""
    return service.month_summary(user.id, month)
