# Docker infrastructure (ADR-002)

## Files

| File                                 | Purpose                                                                             |
| ------------------------------------ | ----------------------------------------------------------------------------------- |
| `docker-compose.yml`                 | Base: all services, health checks, dependency order, named volumes                  |
| `docker-compose.dev.yml`             | Dev overlay: `dev` build targets, source mounts, localhost-only ports               |
| `docker-compose.prod.yml`            | Prod overlay (ADR-018): hardened containers, Docker secrets, TLS proxy, migrate job |
| `infrastructure/docker/*.Dockerfile` | Multi-stage images (`base` / `dev` / `prod`), prod runs as non-root                 |
| `infrastructure/temporal/`           | Temporal config template, start wrapper, schema and namespace setup                 |
| `.env.example`                       | Local dev defaults. Copy to `.env`. Never use these in production                   |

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
- **Redis:** AOF persistence is on (`--appendonly yes`) with a named volume, so cached/coordination state survives container recreation. It has no password: nothing in the application uses it yet, it is on the internal network in production and never published. Add `requirepass` before any client is added (ADR-018 limitation).
- **Image pinning:** every third-party image and every Dockerfile base is pinned by tag **and** digest (ADR-018; `test_prod_compose.py` enforces it). Moving a pin is a deliberate change: look up the new digest with `docker buildx imagetools inspect <tag>`, rebuild, run `make ci`. The development overlay shares the Dockerfile pins.
- **Prod policy:** see "Production stack" below. The dev overlay is unchanged: containers run as root for bind-mount convenience and publish localhost-only ports.
- **Temporal databases:** `temporal` and `temporal_visibility` live in the same Postgres instance as the application database, created by `temporal-schema`. The schema job passes credentials through `SQL_*` env vars, not the command line.
- **Worker:** runs the real execution worker (ADR-011, see [execution](execution.md)); healthy only while Temporal reports a poller on its task queue. It reflects the database tables lazily, so it can start before migrations ran.

## Commands

`make up`, `make down`, `make reset` (deletes volumes), `make search-up`, `make search-down`, `make logs`, `make ps`, `make compose-config`, `make up-prod`, `make down-prod`, `make test-infra`.

## Web search: SearXNG (ADR-021)

`searxng` is a compose service in the **`search` profile**: `make up` does not start it (it is a heavy container and the stack stays light on battery). Start it with `make search-up` (generates `SEARXNG_SECRET` in `.env` on first use, waits for the health check) and stop it with `make search-down`; in production use `COMPOSE_PROFILES=search make up-prod` with `SEARXNG_SECRET` in `.env.prod`.

- **Network**: it joins only the `search` network, shared with the worker. It has **no `ports:` entry** in any overlay, so the browser and the host cannot reach it. The worker reaches it by service name at `http://searxng:8080` (`AGENTFLOW_SEARXNG_URL`). It cannot reach Postgres, Redis or Temporal (it is not on their networks). The network is not `internal` because SearXNG must reach the search engines; its queries leave the machine.
- **Hardening**: image pinned by tag (`searxng/searxng:2026.11.17-b99cf7496`, and by digest in the prod overlay), non-root user 977, read-only root filesystem with tmpfs for `/tmp` and `/var/cache/searxng`, all capabilities dropped, `no-new-privileges`, health check on `/healthz`, resource limits in prod.
- **Config** (`infrastructure/searxng/settings.yml`, mounted read-only): fixed engine list (duckduckgo, brave, mojeek), JSON output only, bot limiter off (one trusted client), no Valkey, engine timeouts of 4 s (maximum 6 s), safe search on. `secret_key` is the SearXNG refuse-to-start placeholder; the real value comes from `SEARXNG_SECRET`.
- **Redis** is now used by the worker for the `web.search` cache and per-Execution budget (`AGENTFLOW_REDIS_URL`, default `redis://redis:6379/0` in compose). It still has no password.
- Worker settings: `AGENTFLOW_SEARCH_PROVIDER` (`searxng` | `mock`), `AGENTFLOW_SEARXNG_URL`, `AGENTFLOW_SEARCH_CACHE_ENABLED`, `AGENTFLOW_SEARCH_CACHE_TTL_SECONDS`, `AGENTFLOW_SEARCH_MAX_PER_EXECUTION`, `AGENTFLOW_REDIS_URL`. See [tools](tools.md#web-search-adr-021).

## Production stack (ADR-018)

`make up-prod` runs everything on one Docker host (details: [security](security.md), [secrets](secrets.md), [deploy-and-rollback](../runbooks/deploy-and-rollback.md)):

```text
proxy (Caddy, TLS, the only published port, 127.0.0.1:8443)
  |-> web  -> api            (default network)
  '-> api                    (webhook and OAuth callback routes only)
api, worker ---------------- data network (internal, no internet route) ---- postgres, redis, temporal, temporal-ui
migrate (one-shot, `alembic upgrade head`) must complete before api and worker start
```

- `docker-compose.prod.yml` is an overlay on the base file: the base keeps every service, health check and dependency; the overlay adds `image` pins, `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, tmpfs scratch, `deploy.resources.limits` (CPU, memory, PIDs), log rotation, networks, Docker secrets and the `migrate` and `proxy` services. Third-party images run unprivileged where their image allows it (`postgres` as uid 70, `redis`, Temporal as `temporal`, Caddy as 10001) so no capability has to be added back.
- Application images are multi-stage: the `prod` stage copies only the virtualenv and the code onto a clean pinned base, without `uv`, `pip`, `npm`, compilers or tests, runs as uid 10001 and compiles bytecode at build time so the read-only filesystem is enough. The web image keeps its files root-owned; only the Next.js cache is a tmpfs.
- Postgres and Temporal read the password from `POSTGRES_PASSWORD_FILE` (the Temporal scripts read it from the file when the variable is empty). The base file's `POSTGRES_PASSWORD` is optional now; `docker-compose.dev.yml` restores the "must be set" check for development.
- Compose prints `The "POSTGRES_PASSWORD" variable is not set` for the production stack: the base file still interpolates it into the development-style `AGENTFLOW_DATABASE_URL`, which the production overlay replaces. The warning is harmless.
- Configuration for a run is `.env.prod` (non-secret, created from `.env.prod.example`) plus `./secrets`.
