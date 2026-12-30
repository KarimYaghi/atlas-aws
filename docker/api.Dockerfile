# ATLAS API image (PHASE7_SPEC Section 2). Multi-stage: uv resolves the locked
# environment in the builder; runtime is slim Python with the venv, src/, and
# alembic copied in. The SAME image runs three roles — uvicorn (api),
# `alembic upgrade head` (migrate), `atlas schedule` (scheduler) — the command
# comes from compose. No --reload baked in.

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_LINK_MODE=copy
# dependency layer: re-runs only when the lockfile changes
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# project layer: editable install pointing at /app/src (same path at runtime)
COPY src/ src/
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
RUN useradd --create-home atlas
WORKDIR /app
COPY --from=builder /app/.venv .venv
COPY src/ src/
COPY alembic/ alembic/
COPY alembic.ini ./
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER atlas
# Health = the api role answering /healthz. compose disables this check for
# the migrate and scheduler roles, which run no server.
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz', timeout=2)"]
CMD ["uvicorn", "atlas.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
