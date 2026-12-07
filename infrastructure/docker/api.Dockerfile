# syntax=docker/dockerfile:1
FROM python:3.13-slim@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50 AS base
COPY --from=ghcr.io/astral-sh/uv:0.12.0@sha256:606e70c71c852d03f611b1e56a195d08648507018a7057fab82c4974c4eae105 /uv /usr/local/bin/uv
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

# Runtime image: only the virtualenv and the code, no uv, pip, compilers or tests. Runs as an
# unprivileged user with a read-only root filesystem (see docker-compose.prod.yml).
FROM python:3.13-slim@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50 AS prod
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/apps/api:/app/packages/llm/src:/app/packages/workflow-schema-py:/app/packages/workflow-validation-py:/app/packages/workflow-generator:/app/packages/integrations/src:/app/packages/execution-contract:/app/packages/agent-runtime/src:/app/packages/tools/src
# Patch what the pinned base image still ships vulnerable (Debian fixed it after the base was
# built); drop this line when a newer base digest contains the fix.
RUN apt-get update && apt-get install -y --no-install-recommends --only-upgrade libzstd1 \
      libssl3t64 openssl openssl-provider-legacy \
 && rm -rf /var/lib/apt/lists/*
# No package or build tooling in the runtime image: pip/setuptools/wheel are not needed to run.
RUN rm -rf /usr/local/lib/python3.13/site-packages/pip* /usr/local/lib/python3.13/site-packages/setuptools* \
      /usr/local/lib/python3.13/site-packages/wheel* /usr/local/bin/pip* \
 && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin agentflow
WORKDIR /app
COPY --from=base /opt/venv /opt/venv
COPY apps/api apps/api
COPY packages/llm packages/llm
COPY packages/workflow-schema-py packages/workflow-schema-py
COPY packages/workflow-validation-py packages/workflow-validation-py
COPY packages/workflow-generator packages/workflow-generator
COPY packages/integrations packages/integrations
COPY packages/execution-contract packages/execution-contract
COPY packages/agent-runtime packages/agent-runtime
COPY packages/tools packages/tools
RUN python -m compileall -q apps packages
USER agentflow
EXPOSE 8000
# No access log (query strings carry stream tokens and OAuth state): the app logs its own JSON line.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header"]
