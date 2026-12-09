"""GET /health and GET /categories."""

from fastapi import APIRouter, Response, status

from expense_api.api.deps import AllServices
from expense_api.domain import Category, Kind
from expense_api.schemas import CategoryOut, Health

router = APIRouter(tags=["system"])


@router.get("/health", responses={503: {"model": Health}})
def health(services: AllServices, response: Response) -> Health:
    """Is the API up, and can it reach its storage? Monitoring tools call this."""
    storage = services.storage
    if not storage.transactions.ping():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="error", storage=storage.name, database="unreachable")
    return Health(status="ok", storage=storage.name, database="ok")


@router.get("/categories", tags=["categories"])
def list_categories(kind: Kind | None = None) -> list[CategoryOut]:
    """All categories, or only those allowed for `?kind=income` / `?kind=expense`."""
    categories = [c for c in Category if kind is None or c.applies_to in ("both", kind.value)]
    return [CategoryOut(value=c, label=c.label, applies_to=c.applies_to) for c in categories]
