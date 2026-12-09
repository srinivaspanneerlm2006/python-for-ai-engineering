# Expense API

Project 3 of my [*Python for AI Engineering*](../README.md) roadmap: the Project 1
Expense Tracker domain as a REST API, built with FastAPI and PostgreSQL (in Docker).
Later milestones add summaries, authentication and deployment.

## Status
- **M1 FastAPI basics ✅**: CRUD for transactions, Pydantic request/response schemas,
  status codes (201 + Location, 204, 404, 422), OpenAPI docs
- **M2 PostgreSQL ✅**: PostgreSQL 18 in Docker Compose, SQLAlchemy 2.0, Alembic migrations,
  settings from `.env`, CHECK constraints in the database, `/health` checks the database
- **M3 API design ✅**: filters, sorting and paging for transactions, budgets per category
  and month, a monthly summary, and one error format for everything (RFC 9457 problem+json)
- M4–M6: auth, quality, shipping

## Run
Needs [uv](https://docs.astral.sh/uv/) and Docker.
```
uv sync
cp .env.example .env          # then set your own POSTGRES_PASSWORD in .env
docker compose up -d          # PostgreSQL on 127.0.0.1:5434, data in a Docker volume
uv run alembic upgrade head   # create / update the tables
uv run fastapi dev            # http://127.0.0.1:8000  (auto-reload while coding)
```
Open **http://127.0.0.1:8000/docs**: interactive documentation where every endpoint can be
tried from the browser. Data now survives server restarts.

No Docker? `EXPENSE_API_STORAGE=memory uv run fastapi dev` runs with in-memory storage.

```
curl -X POST http://127.0.0.1:8000/transactions -H 'Content-Type: application/json' \
     -d '{"kind": "expense", "amount": "15.50", "category": "food", "note": "tea"}'
curl http://127.0.0.1:8000/transactions
```

Database commands:
```
docker compose ps                                      # is it running and healthy?
docker compose exec db psql -U expense -d expense      # SQL prompt (\d transactions, \q)
docker compose stop                                    # stop; data kept
docker compose down -v                                 # remove container AND data (careful)
uv run alembic current / history                       # which migration is applied
```

## Endpoints
| Method | URL | Success |
|---|---|---|
| GET | `/health` | 200 (503 if the database is unreachable) |
| GET | `/categories?kind=income` | 200 |
| POST | `/transactions` | 201 + `Location` |
| GET | `/transactions?…filters` | 200, one page with `total` |
| GET | `/transactions/{id}` | 200 / 404 |
| PATCH | `/transactions/{id}` | 200 / 404 / 422 |
| DELETE | `/transactions/{id}` | 204 / 404 |
| GET | `/budgets?month=2026-12` | 200, with spent / remaining / exceeded |
| PUT | `/budgets/{month}/{category}` `{"limit": "3000"}` | 201 created / 200 replaced |
| DELETE | `/budgets/{month}/{category}` | 204 / 404 |
| GET | `/summary?month=2026-12` | 200: income, expense, balance, per category, budgets |

Transaction filters (all optional, combined with AND):
`kind`, `category`, `month=2026-12` *or* `start` / `end` (inclusive dates), `q` (text in the
note, case-insensitive), `sort` (`-occurred_on` default, `occurred_on`, `-amount`, `amount`),
`limit` (1–100, default 20), `offset`. Unknown parameters are rejected, so typos never
silently return everything.

```
curl 'http://127.0.0.1:8000/transactions?category=food&month=2026-12&q=tea&sort=-amount'
curl -X PUT http://127.0.0.1:8000/budgets/2026-12/food -H 'Content-Type: application/json' -d '{"limit": "3000"}'
curl 'http://127.0.0.1:8000/summary?month=2026-12'
```

Every error has one shape, `Content-Type: application/problem+json`:
```json
{"type": "/problems/validation-error", "title": "Your request has invalid fields",
 "status": 422, "detail": "1 field is invalid",
 "errors": [{"field": "query.month", "message": "must be a month like 2026-12 (YYYY-MM)"}]}
```
`type` is one of `/problems/validation-error`, `/problems/rule-violation`, `/problems/not-found`,
`/problems/internal-error`, or `about:blank` for plain HTTP errors (unknown URL, wrong method).

## Design
```
api/               HTTP only, one router per topic: system, transactions, budgets, reports
  problems.py      every error -> application/problem+json;  deps.py  Depends() -> services
   ↓
service.py         business rules: TransactionService, BudgetService, ReportService
   ↓
repository.py      storage interfaces (Protocols), Storage box, in-memory versions
sql_repository.py  PostgreSQL versions: WHERE / ORDER BY / GROUP BY / upsert run in the database
db.py              tables as classes + CHECK constraints      migrations/  Alembic versions
config.py          Settings from environment / .env (password is a SecretStr)
schemas.py         Pydantic: TransactionCreate / Update / Out   domain.py  kinds, categories, paise
main.py            create_app(): picks the storage, error handlers   app.py  the server's app
```
Secrets: `.env` is git-ignored; only `.env.example` (no real password) is in the repository.

## Quality checks
```
uv run pytest                    # 160 tests; API tests run on memory AND PostgreSQL
uv run pytest -m "not postgres"  # without Docker
uv run ruff check . && uv run mypy
```
PostgreSQL tests use a separate `expense_test` database and are skipped if Docker is down.
