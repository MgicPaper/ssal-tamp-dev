# syntax=docker/dockerfile:1
# ssal-tamp backend (FastAPI). Built by deploy/docker-compose.yml; see the root README.

ARG PYTHON_IMAGE=python:3.14-slim-trixie

FROM ghcr.io/astral-sh/uv:0.13 AS uv

# ---- build: resolve the locked dependencies into /app/.venv -----------------------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first (cached layer), then the project itself as a regular (non-editable) wheel.
# No `--mount=type=cache`: Railway builds this file too and rejects cache mounts without
# its own id prefix.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# ---- runtime ----------------------------------------------------------------------------
FROM ${PYTHON_IMAGE}
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# Alembic reads alembic.ini + alembic/ from the working directory (`alembic upgrade head`).
COPY alembic.ini ./
COPY alembic ./alembic

# FORWARDED_ALLOW_IPS is uvicorn's default for --forwarded-allow-ips; compose passes the
# flag explicitly with the nginx network's subnet.
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FORWARDED_ALLOW_IPS=127.0.0.1

USER app:app
EXPOSE 8000

# Migrations run in the one-shot `migrate` compose service before this starts.
# The uvicorn access log is off on purpose: nginx writes a masked access log instead,
# and uvicorn's would contain /api/public/qr/<token> paths verbatim.
CMD ["uvicorn", "ssal_tamp.main:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--no-server-header", "--proxy-headers", \
     "--no-access-log", "--timeout-graceful-shutdown", "10"]
