"""HTTP routes. Each function = one URL + one HTTP method. Only HTTP work happens here:
read the request, call the service, choose the status code.

    Method  URL                       Meaning                 Success
    GET     /health                   server + database alive? 200 (503 if the database is down)
    GET     /categories               allowed categories      200
    POST    /transactions             create                  201 Created (+ Location header)
    GET     /transactions             list (one page)         200
    GET     /transactions/{id}        read one                200 (404 if missing)
    PATCH   /transactions/{id}        change some fields      200 (404 if missing)
    DELETE  /transactions/{id}        remove                  204 No Content (404 if missing)
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from expense_api.domain import Category, Kind
from expense_api.schemas import (
    CategoryOut,
    Health,
    TransactionCreate,
    TransactionOut,
    TransactionPage,
    TransactionUpdate,
)
from expense_api.service import TransactionService

router = APIRouter()


def get_service(request: Request) -> TransactionService:
    """Dependency: FastAPI calls this and passes the result into each route.

    Tests replace it with app.dependency_overrides, or build the app with another repository.
    """
    service: TransactionService = request.app.state.service
    return service


Service = Annotated[TransactionService, Depends(get_service)]
TransactionId = Annotated[int, Path(ge=1, le=2**31 - 1, description="Transaction id")]


@router.get("/health", tags=["system"], responses={503: {"model": Health}})
def health(request: Request, service: Service, response: Response) -> Health:
    """Is the API up, and can it reach its storage? Monitoring tools call this."""
    storage = request.app.state.storage
    if not service.repository.ping():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="error", storage=storage, database="unreachable")
    return Health(status="ok", storage=storage, database="ok")


@router.get("/categories", tags=["categories"])
def list_categories(kind: Kind | None = None) -> list[CategoryOut]:
    """All categories, or only those allowed for `?kind=income` / `?kind=expense`."""
    categories = [c for c in Category if kind is None or c.applies_to in ("both", kind.value)]
    return [CategoryOut(value=c, label=c.label, applies_to=c.applies_to) for c in categories]


@router.post("/transactions", status_code=status.HTTP_201_CREATED, tags=["transactions"])
def create_transaction(
    body: TransactionCreate, service: Service, request: Request, response: Response
) -> TransactionOut:
    created = service.create(body)
    # REST convention: 201 + a Location header saying where the new thing lives.
    response.headers["Location"] = str(
        request.url_for("get_transaction", transaction_id=created.id)
    )
    return created


@router.get("/transactions", tags=["transactions"])
def list_transactions(
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransactionPage:
    """Newest first. Use `offset` to get the next page: offset=20, offset=40, ..."""
    return service.list(limit=limit, offset=offset)


@router.get("/transactions/{transaction_id}", tags=["transactions"])
def get_transaction(transaction_id: TransactionId, service: Service) -> TransactionOut:
    return service.get(transaction_id)


@router.patch("/transactions/{transaction_id}", tags=["transactions"])
def update_transaction(
    transaction_id: TransactionId, body: TransactionUpdate, service: Service
) -> TransactionOut:
    return service.update(transaction_id, body)


@router.delete(
    "/transactions/{transaction_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["transactions"],
)
def delete_transaction(transaction_id: TransactionId, service: Service) -> None:
    service.delete(transaction_id)
