# syntax=docker/dockerfile:1
FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.12.0 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONPATH=/app/apps/api:/app/packages/llm/src:/app/packages/workflow-schema-py:/app/packages/workflow-validation-py:/app/packages/workflow-generator:/app/packages/integrations/src:/app/packages/execution-contract:/app/packages/agent-runtime/src:/app/packages/tools/src
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
COPY packages/llm/pyproject.toml packages/llm/pyproject.toml
COPY packages/workflow-schema-py/pyproject.toml packages/workflow-schema-py/pyproject.toml
COPY packages/workflow-validation-py/pyproject.toml packages/workflow-validation-py/pyproject.toml
COPY packages/workflow-generator/pyproject.toml packages/workflow-generator/pyproject.toml
# Shared workspace packages imported by the API (ADR-013, ADR-011); uv installs their dependencies.
COPY packages/integrations packages/integrations
COPY packages/execution-contract packages/execution-contract
COPY packages/agent-runtime packages/agent-runtime
COPY packages/tools packages/tools
RUN uv sync --frozen --no-dev --no-install-workspace --package agentflow-api

FROM base AS dev
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "apps/api"]

FROM base AS prod
RUN useradd --system --uid 10001 agentflow
COPY apps/api apps/api
COPY packages packages
USER agentflow
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
