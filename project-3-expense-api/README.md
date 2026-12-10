# Expense API

[![Expense API CI](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/expense-api.yml/badge.svg)](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/expense-api.yml)

Project 3 of my [*Python for AI Engineering*](../README.md) roadmap: the Project 1
Expense Tracker domain as a REST API, built with FastAPI and PostgreSQL (in Docker).
Each user logs in and sees only their own data. Ships as a Docker image: one
`docker compose up` starts the database, applies the migrations and runs the API.

## Status
- **M1 FastAPI basics ✅**: CRUD for transactions, Pydantic request/response schemas,
  status codes (201 + Location, 204, 404, 422), OpenAPI docs
- **M2 PostgreSQL ✅**: PostgreSQL 18 in Docker Compose, SQLAlchemy 2.0, Alembic migrations,
  settings from `.env`, CHECK constraints in the database, `/health` checks the database
- **M3 API design ✅**: filters, sorting and paging for transactions, budgets per category
  and month, a monthly summary, and one error format for everything (RFC 9457 problem+json)
- **M4 Auth ✅**: users, Argon2id password hashing, JWT login tokens (OAuth2 password
  flow), every transaction and budget belongs to one user, others get 404
- **M5 Quality ✅**: request ids + one log line per request (text or JSON, no secrets),
  CORS for named front-ends, GitHub Actions CI with a real PostgreSQL, faster tests
- **M6 Ship ✅**: Docker image (multi-stage, non-root, health check), compose runs
  db -> migrate -> api, CI builds the image and smoke-tests the running stack

## Run it with Docker (no Python needed)
```
cp .env.example .env          # then set your own POSTGRES_PASSWORD and JWT_SECRET in .env
docker compose up -d --build  # db (healthy) -> migrate (alembic upgrade head) -> api
docker compose ps             # api "healthy", migrate "Exited (0)"
```
Open **http://127.0.0.1:8080/docs**. Logs: `docker compose logs -f api` (JSON, one line
per request). After changing the code, run the same `up -d --build` again.

| Service | What it does |
|---|---|
| `db` | PostgreSQL 18, data in the `pgdata` volume, only on 127.0.0.1:5434 |
| `migrate` | runs `alembic upgrade head` once and exits; the api waits for it to succeed |
| `api` | the image from `Dockerfile`, on 127.0.0.1:8080; non-root, read-only filesystem |

The image (`Dockerfile`) has two stages: `build` installs the exact `uv.lock` versions
with uv; `runtime` copies only the finished virtual environment and the migrations.
No uv, no source tree, no tests and no `.env` inside; secrets arrive as environment
variables at run time. Docker checks `/health` every 15 s.

## Run it for development
Needs [uv](https://docs.astral.sh/uv/) and Docker.
```
uv sync
cp .env.example .env          # then set your own POSTGRES_PASSWORD and JWT_SECRET in .env
docker compose up -d db       # only PostgreSQL, on 127.0.0.1:5434, data in a Docker volume
uv run alembic upgrade head   # create / update the tables
uv run fastapi dev            # http://127.0.0.1:8000  (auto-reload while coding)
```
Open **http://127.0.0.1:8000/docs**: interactive documentation where every endpoint can be
tried from the browser. First `POST /auth/register`, then press **Authorize** and log in
with your email as the username. Data survives server restarts.

No Docker? `EXPENSE_API_STORAGE=memory uv run fastapi dev` runs with in-memory storage.

```
curl -X POST http://127.0.0.1:8000/auth/register -H 'Content-Type: application/json' \
     -d '{"email": "me@example.com", "password": "a long passphrase"}'
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/auth/token \
     -d 'username=me@example.com&password=a long passphrase' | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl -X POST http://127.0.0.1:8000/transactions -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"kind": "expense", "amount": "15.50", "category": "food", "note": "tea"}'
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/transactions
```

Database commands:
```
docker compose ps                                      # is it running and healthy?
docker compose exec db psql -U expense -d expense      # SQL prompt (\d transactions, \q)
docker compose stop                                    # stop; data kept
docker compose down -v                                 # remove container AND data (careful)
uv run alembic current / history                       # which migration is applied
```

Backups (the volume is NOT a backup: `down -v` or a broken disk loses it):
```
docker compose exec -T db pg_dump -U expense -d expense -Fc > expense-$(date +%F).dump
docker compose exec -T db pg_restore -U expense -d expense --clean --if-exists < expense-2026-12-10.dump
```
Keep dump files outside this folder (they hold everyone's data and password hashes), and
try a restore now and then: a backup nobody has restored is only a hope.

## Before putting it on the internet
This project runs on `127.0.0.1` only. On a real server, also:
- **HTTPS**: put a reverse proxy (Caddy, nginx, Traefik) in front. Without it, passwords
  and tokens cross the network in plain text. Then start uvicorn with
  `--proxy-headers --forwarded-allow-ips=<proxy address>` so it trusts only that proxy.
- **Secrets** from the host's secret store, not a copied `.env`; a new `JWT_SECRET` logs
  everyone out (rotate it if it ever leaks).
- **Login rate limiting** (at the proxy): Argon2 makes each guess slow, not impossible.
- **More processes** for more traffic: several api containers behind the proxy, or
  `uvicorn --workers N`. Each process has its own database connection pool.
- Scheduled `pg_dump` backups, kept somewhere else, and log collection (`LOG_FORMAT=json`).

## Endpoints
| Method | URL | Success |
|---|---|---|
| GET | `/health` | 200 (503 if the database is unreachable) — public |
| GET | `/categories?kind=income` | 200 — public |
| POST | `/auth/register` `{"email", "password"}` | 201 / 409 email taken |
| POST | `/auth/token` (form: `username`=email, `password`) | 200 `{"access_token", ...}` / 401 |
| GET | `/auth/me` | 200 / 401 |
| POST | `/transactions` | 201 + `Location` |
| GET | `/transactions?…filters` | 200, one page with `total` |
| GET | `/transactions/{id}` | 200 / 404 |
| PATCH | `/transactions/{id}` | 200 / 404 / 422 |
| DELETE | `/transactions/{id}` | 204 / 404 |
| GET | `/budgets?month=2026-12` | 200, with spent / remaining / exceeded |
| PUT | `/budgets/{month}/{category}` `{"limit": "3000"}` | 201 created / 200 replaced |
| DELETE | `/budgets/{month}/{category}` | 204 / 404 |
| GET | `/summary?month=2026-12` | 200: income, expense, balance, per category, budgets |

Everything below `/auth` needs `Authorization: Bearer <token>` (401 without) and only
ever touches the logged-in user's rows: another user's transaction is a 404, exactly like
one that does not exist. Tokens last 30 minutes (`ACCESS_TOKEN_MINUTES`).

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
`/problems/unauthorized` (401), `/problems/conflict` (409), `/problems/internal-error`, or `about:blank` for plain HTTP errors (unknown URL, wrong method).

## Design
```
api/               HTTP only, one router per topic: system, auth, transactions, budgets, reports
  problems.py      every error -> application/problem+json
  deps.py          Depends(): CurrentUser (token -> user, or 401), services
security.py        Argon2id password hashing (pwdlib), JWT issue / verify (PyJWT, HS256 only)
   ↓
service.py         business rules: TransactionService, BudgetService, ReportService, AuthService
   ↓
repository.py      storage interfaces (Protocols), Storage box, in-memory versions
sql_repository.py  PostgreSQL versions: WHERE / ORDER BY / GROUP BY / upsert run in the database
db.py              tables as classes + CHECK constraints      migrations/  Alembic versions
config.py          Settings from environment / .env (password is a SecretStr)
schemas.py         Pydantic: TransactionCreate / Update / Out   domain.py  kinds, categories, paise
main.py            create_app(): storage, services, error handlers, middleware, CORS
app.py             the server's app: reads .env, sets up logging
Dockerfile, compose.yaml, .dockerignore    the image and the db -> migrate -> api stack
logging_config.py  text / JSON log lines with the request id;  api/middleware.py  request log
```
## Logs, request ids, CORS
Every response has an `X-Request-ID` header (a caller's own safe id is kept). Each request
writes one log line with that id, method, path, status, time and user id. Bodies, tokens,
query strings and emails are never logged. A 500 error tells the user its request id.
```
LOG_FORMAT=json uv run fastapi dev     # {"level": "INFO", "message": "POST /transactions -> 201", ...}
```
Browser front-ends on other origins must be listed: `CORS_ORIGINS=http://localhost:5173`.
`*` is refused on purpose. CORS only limits browsers; the JWT login protects the data.

## Continuous integration
`.github/workflows/expense-api.yml` runs on every push / pull request touching this project:
`uv sync --locked`, ruff, mypy, `alembic upgrade head` + `alembic check` (models and
migrations agree), and all tests against a real PostgreSQL 18 service. `REQUIRE_POSTGRES=1`
makes a missing database fail the build instead of skipping those tests. A second job
builds the Docker image, starts the whole compose stack and calls the real API
(health, register, log in, add a transaction, 401 without a token, not running as root).

Secrets: `.env` is git-ignored; only `.env.example` (no real password) is in the repository.
`JWT_SECRET` signs every token: anyone who has it can log in as anyone, so it is long,
random and only in `.env`.

## Quality checks
```
uv run pytest                    # 283 tests; API tests run on memory AND PostgreSQL
uv run pytest -m "not postgres"  # without Docker
uv run ruff check . && uv run mypy
```
PostgreSQL tests use a separate `expense_test` database and are skipped if Docker is down.
