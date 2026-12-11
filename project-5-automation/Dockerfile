# AI Automation System image: runs the Telegram bot (or any `automation` command).
#   build   : uv installs the locked dependencies + our package into /app/.venv
#   runtime : Python + that .venv only. No uv, no tests, no .env, no dev tools.
#
#   docker compose --profile bot up -d --build      (db + bot)
#
# Not in the image: the weekly digest (it runs Projects 2 and 4 from their folders, so it
# runs on the host with the systemd timer) and the agent eval (needs Project 3, a dev
# dependency).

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
# The lock file also lists Project 3 (a dev-only path dependency, ../project-3-expense-api)
# that is not in this build context, so `uv sync` would fail looking for it. Instead:
# export the locked runtime dependencies (exact versions + hashes, no dev) and install
# those. --frozen = use uv.lock as is; CI's `uv sync --locked` checks it is up to date.
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --no-emit-project --format requirements.txt -o requirements.txt \
 && uv venv /app/.venv \
 && uv pip install --python /app/.venv/bin/python --require-hashes --no-deps -r requirements.txt
COPY README.md ./
COPY src ./src
RUN uv pip install --python /app/.venv/bin/python --no-deps .

# ---------- stage 2: runtime ----------
FROM ${PYTHON_IMAGE} AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER app
# Exec form: the bot is PID 1 and gets `docker stop`'s SIGTERM (Python: KeyboardInterrupt
# only for SIGINT, so compose sets stop_signal: SIGINT for a clean "stopped").
ENTRYPOINT ["automation"]
CMD ["bot"]
