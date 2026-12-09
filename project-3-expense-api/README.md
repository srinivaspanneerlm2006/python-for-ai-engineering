# Expense API

Project 3 of my [*Python for AI Engineering*](../README.md) roadmap: the Project 1
Expense Tracker domain as a REST API, built with FastAPI. Later milestones add
PostgreSQL (in Docker), authentication and deployment.

## Status
- **M1 FastAPI basics ✅**: CRUD for transactions, Pydantic request/response schemas,
  status codes (201 + Location, 204, 404, 422), OpenAPI docs, in-memory storage
- M2–M6: PostgreSQL + migrations, filtering and summaries, auth, quality, shipping

## Run
```
uv sync
uv run fastapi dev            # http://127.0.0.1:8000  (auto-reload while coding)
```
Open **http://127.0.0.1:8000/docs**: interactive documentation where every endpoint can be
tried from the browser. Data is in memory in M1, so it is gone when the server stops.

```
curl -X POST http://127.0.0.1:8000/transactions -H 'Content-Type: application/json' \
     -d '{"kind": "expense", "amount": "15.50", "category": "food", "note": "tea"}'
curl http://127.0.0.1:8000/transactions
```

## Endpoints (M1)
| Method | URL | Success |
|---|---|---|
| GET | `/health` | 200 |
| GET | `/categories?kind=income` | 200 |
| POST | `/transactions` | 201 + `Location` |
| GET | `/transactions?limit=20&offset=0` | 200 (newest first, with `total`) |
| GET | `/transactions/{id}` | 200 / 404 |
| PATCH | `/transactions/{id}` | 200 / 404 / 422 |
| DELETE | `/transactions/{id}` | 204 / 404 |

## Design
```
routes.py      HTTP only: URL + method -> call the service -> status code
   ↓
service.py     business rules (category must match kind, PATCH checks the merged result)
   ↓
repository.py  storage behind a Protocol: in-memory now, PostgreSQL in M2
schemas.py     Pydantic: TransactionCreate / Update / Out   domain.py  kinds, categories, paise
main.py        create_app(): routes + error handlers (DomainError -> 422, NotFoundError -> 404)
```

## Quality checks
```
uv run pytest      # 30 tests through HTTP with TestClient
uv run ruff check . && uv run mypy
```
