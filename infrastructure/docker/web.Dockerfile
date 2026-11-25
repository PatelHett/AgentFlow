# syntax=docker/dockerfile:1
FROM node:24-slim AS base
ENV NEXT_TELEMETRY_DISABLED=1 CI=true
RUN npm install --global pnpm@12.3.4
WORKDIR /app
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc ./
COPY apps/web/package.json apps/web/package.json
COPY packages/shared-types/package.json packages/shared-types/package.json
COPY packages/workflow-schema/package.json packages/workflow-schema/package.json
RUN pnpm install --frozen-lockfile

FROM base AS dev
EXPOSE 3000
CMD ["pnpm", "--filter", "@agentflow/web", "exec", "next", "dev", "--hostname", "0.0.0.0"]

FROM base AS builder
COPY tsconfig.base.json ./
COPY packages packages
COPY apps/web apps/web
RUN pnpm --filter @agentflow/web build

FROM node:24-slim AS prod
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
RUN useradd --system --uid 10001 agentflow
COPY --from=builder --chown=agentflow /app/apps/web/.next/standalone ./
COPY --from=builder --chown=agentflow /app/apps/web/.next/static apps/web/.next/static
COPY --from=builder --chown=agentflow /app/apps/web/public apps/web/public
USER agentflow
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
