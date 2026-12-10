# Document Assistant image (same two-stage pattern as Project 3):
#   build   : uv installs the locked dependencies + our package into /app/.venv
#   runtime : Python + that .venv + migrations only. No uv, no tests, no .env, no data.
#
#   docker compose up -d --build api     (builds this, migrates, starts the API)

ARG PYTHON_IMAGE=python:3.14-slim-trixie

# ---------- stage 1: build ----------
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
# No BuildKit cache mounts (not every Docker builder has them): plain RUN steps.
ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first (slow, rarely change), our code second (fast, changes often).
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# ---------- stage 2: runtime ----------
FROM ${PYTHON_IMAGE} AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status != 200)"]

# 0.0.0.0 inside the container; compose publishes it on 127.0.0.1 of the host only.
# Exec form: uvicorn is PID 1, gets `docker stop`'s signal and shuts down cleanly.
CMD ["uvicorn", "doc_assistant.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
