# Docker infrastructure (ADR-002)

## Files

| File                                 | Purpose                                                                 |
| ------------------------------------ | ----------------------------------------------------------------------- |
| `docker-compose.yml`                 | Base: all services, health checks, dependency order, named volumes      |
| `docker-compose.dev.yml`             | Dev overlay: `dev` build targets, source mounts, localhost-only ports   |
| `docker-compose.prod.yml`            | Prod overlay: `prod` targets, `restart: unless-stopped`, no infra ports |
| `infrastructure/docker/*.Dockerfile` | Multi-stage images (`base` / `dev` / `prod`), prod runs as non-root     |
| `infrastructure/temporal/`           | Temporal config template, start wrapper, schema and namespace setup     |
| `.env.example`                       | Local dev defaults. Copy to `.env`. Never use these in production       |

## Services and startup order

```text
postgres (healthy) ─┬─> temporal-schema (one-shot) ─> temporal (healthy) ─┬─> temporal-namespace (one-shot) ─┐
redis (healthy) ────┘                                                     └─> temporal-ui                     │
                                                                                                             v
                                                                           api (healthy) ─> web         worker, api, web
```

`api`, `web` and `worker` wait for postgres and redis to be healthy and for `temporal-namespace` to complete. `web` additionally waits for a healthy `api`.

## Decisions

- **Temporal image:** `temporalio/auto-setup` stopped at 1.29.x, so we use `temporalio/server` plus `temporalio/admin-tools` for a one-shot schema job (`temporal-sql-tool`) and a one-shot namespace job. Temporal shares the Postgres instance, in separate `temporal` and `temporal_visibility` databases.
- **Temporal config:** the server config loader does not expand environment variables, so `infrastructure/temporal/start.sh` renders `docker.yaml.tmpl` at container start. Values are replaced literally and YAML-quoted, so special characters in passwords are safe.
- **Temporal health check:** a TCP check on the frontend port (the image has no CLI). Real gRPC health (`temporal operator cluster health`) is verified by `temporal-namespace`, which gates the application services.
- **Ports:** dev binds every published port to `127.0.0.1`. Host ports default to non-standard values (Postgres 5433, Redis 6380, Temporal UI 8233) so they do not clash with local installs; override them in `.env`.
- **Secrets:** compose files define no secret values. `POSTGRES_USER` and `POSTGRES_PASSWORD` use `${VAR:?}` so compose refuses to start without them.
- **Redis:** AOF persistence is on (`--appendonly yes`) with a named volume, so cached/coordination state survives container recreation. It has no password and is never published in prod; add auth before exposing it (ADR-018).
- **Image pinning:** Temporal, `uv` and `pnpm` are pinned to exact versions. Postgres (`17-alpine`), Redis (`8-alpine`), `python:3.13-slim` and `node:24-slim` use floating minor tags; pin by digest in ADR-018.
- **Prod policy:** `restart: unless-stopped`, non-root users, and only `web` publishes a port (all interfaces; put a TLS reverse proxy in front, ADR-018). Dev containers run as root for bind-mount convenience.
- **Temporal databases:** `temporal` and `temporal_visibility` live in the same Postgres instance as the application database, created by `temporal-schema`. The schema job passes credentials through `SQL_*` env vars, not the command line.
- **Worker:** runs the real execution worker (ADR-011, see [execution](execution.md)); healthy only while Temporal reports a poller on its task queue. It reflects the database tables lazily, so it can start before migrations ran.

## Commands

`make up`, `make down`, `make reset` (deletes volumes), `make logs`, `make ps`, `make compose-config`, `make up-prod`, `make down-prod`, `make test-infra`.
