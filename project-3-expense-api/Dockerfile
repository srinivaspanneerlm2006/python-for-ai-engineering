# Expense API image. Two stages:
#   build   : has uv, installs the locked dependencies + our package into /app/.venv
#   runtime : only Python + that .venv + the migrations. No uv, no compilers, no tests,
#             no .env. Smaller image, less for an attacker to use.
#
#   docker build -t expense-api .        (compose.yaml does this for you)

ARG PYTHON_IMAGE=python:3.14-slim-trixie

# ---------- stage 1: build ----------
FROM ${PYTHON_IMAGE} AS build
# uv binary copied from its official image, pinned to the version we use locally.
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
# UV_NO_CACHE: keep no download cache inside the image (it would only add size).
# (Plain RUN steps, no BuildKit cache mounts: works with old and new Docker builders.)
ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first, our code second: Docker caches each step ("layer"). Editing a
# .py file then re-runs only the last, fast step instead of reinstalling everything.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
# --no-editable: install our package INTO .venv, so the runtime stage needs no src/.
RUN uv sync --locked --no-dev --no-editable

# ---------- stage 2: runtime ----------
FROM ${PYTHON_IMAGE} AS runtime
# A normal user: if someone ever breaks into the app, they are not root in the container.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    EXPENSE_API_STORAGE=postgres \
    LOG_FORMAT=json
USER app
EXPOSE 8000

# Docker asks the app itself "are you OK?" every 15 s (/health also checks the database).
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status != 200)"]

# 0.0.0.0 INSIDE the container = reachable through Docker's port mapping (compose limits
# that to 127.0.0.1 on the host). --no-access-log: our middleware already writes one
# line per request with the request id; uvicorn's own line would be a duplicate.
# Exec form (JSON list): uvicorn is PID 1 and gets `docker stop`'s signal directly,
# so it finishes the requests in flight and shuts down cleanly.
CMD ["uvicorn", "expense_api.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
