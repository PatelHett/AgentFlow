# syntax=docker/dockerfile:1
FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.12.0 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONPATH=/app/apps/worker:/app/packages/execution-contract:/app/packages/workflow-schema-py:/app/packages/workflow-validation-py:/app/packages/llm/src:/app/packages/agent-runtime/src:/app/packages/integrations/src:/app/packages/tools/src
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
# Shared workspace packages the worker imports (deps are installed by uv; code comes via PYTHONPATH)
COPY packages/execution-contract packages/execution-contract
COPY packages/workflow-schema-py packages/workflow-schema-py
COPY packages/workflow-validation-py packages/workflow-validation-py
COPY packages/llm packages/llm
COPY packages/agent-runtime packages/agent-runtime
COPY packages/integrations packages/integrations
COPY packages/tools packages/tools
RUN uv sync --frozen --no-dev --no-install-workspace --package agentflow-worker

FROM base AS dev
CMD ["python", "-m", "worker"]

FROM base AS prod
RUN useradd --system --uid 10001 agentflow
COPY apps/worker apps/worker
USER agentflow
CMD ["python", "-m", "worker"]
