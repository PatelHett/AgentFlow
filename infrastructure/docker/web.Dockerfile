# syntax=docker/dockerfile:1
FROM node:24-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS base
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

FROM node:24-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS prod
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
# Patch what the pinned base image still ships vulnerable (Debian fixed it after the base was
# built); drop this line when a newer base digest contains the fix.
RUN apt-get update && apt-get install -y --no-install-recommends --only-upgrade libzstd1 zlib1g \
      libpam-modules libpam-modules-bin libpam-runtime libpam0g \
 && rm -rf /var/lib/apt/lists/*
# No package managers in the runtime image (npm, npx, corepack, yarn), and an unprivileged user.
RUN rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
      /opt/yarn* /usr/local/bin/yarn* \
 && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin agentflow \
 && mkdir -p /app/apps/web/.next/cache && chown agentflow /app/apps/web/.next/cache
# Application files stay root-owned: the process cannot modify its own code. Only the Next.js
# cache directory is writable (a tmpfs in production).
COPY --from=builder /app/apps/web/.next/standalone ./
COPY --from=builder /app/apps/web/.next/static apps/web/.next/static
COPY --from=builder /app/apps/web/public apps/web/public
USER agentflow
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
