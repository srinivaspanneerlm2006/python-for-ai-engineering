"""/transactions: create, read, filter, update, delete.

Method  URL                       Success
POST    /transactions             201 Created + Location header
GET     /transactions?filters     200 one page, newest first by default
GET     /transactions/{id}        200 (404 if missing)
PATCH   /transactions/{id}        200 (404 if missing)
DELETE  /transactions/{id}        204 No Content (404 if missing)
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response, status

from expense_api.api.deps import CurrentUser, Transactions
from expense_api.api.problems import NOT_FOUND, PROBLEM_RESPONSES, UNAUTHORIZED
from expense_api.schemas import (
    TransactionCreate,
    TransactionOut,
    TransactionPage,
    TransactionQuery,
    TransactionUpdate,
)

router = APIRouter(
    prefix="/transactions", tags=["transactions"], responses=PROBLEM_RESPONSES | UNAUTHORIZED
)
TransactionId = Annotated[int, Path(ge=1, le=2**31 - 1, description="Transaction id")]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_transaction(
    body: TransactionCreate,
    user: CurrentUser,
    service: Transactions,
    request: Request,
    response: Response,
) -> TransactionOut:
    created = service.create(user.id, body)
    # REST convention: 201 + a Location header saying where the new thing lives.
    response.headers["Location"] = str(
        request.url_for("get_transaction", transaction_id=created.id)
    )
    return created


@router.get("")
def list_transactions(
    query: Annotated[TransactionQuery, Query()], user: CurrentUser, service: Transactions
) -> TransactionPage:
    """Filter, sort and page. Every filter is optional and they combine with AND:

    `?kind=expense&category=food&month=2026-12&q=tea&sort=-amount&limit=10&offset=0`
    """
    return service.search(user.id, query)


@router.get("/{transaction_id}", responses=NOT_FOUND)
def get_transaction(
    transaction_id: TransactionId, user: CurrentUser, service: Transactions
) -> TransactionOut:
    return service.get(user.id, transaction_id)


@router.patch("/{transaction_id}", responses=NOT_FOUND)
def update_transaction(
    transaction_id: TransactionId, body: TransactionUpdate, user: CurrentUser, service: Transactions
) -> TransactionOut:
    return service.update(user.id, transaction_id, body)


@router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT, responses=NOT_FOUND)
def delete_transaction(
    transaction_id: TransactionId, user: CurrentUser, service: Transactions
) -> None:
    service.delete(user.id, transaction_id)
