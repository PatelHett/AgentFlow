# Production security controls (ADR-018)

What protects the production Compose stack, where it lives and which test proves it. Deployment: [infrastructure](infrastructure.md) and [deploy-and-rollback](../runbooks/deploy-and-rollback.md). Secrets: [secrets](secrets.md).

## Request path

```text
browser --TLS--> Caddy (tls internal, HSTS, 1 MB body cap)
                   |-- /billing/webhooks/*, /integrations/*/callback --> api:8000   (signature / OAuth state authenticate)
                   '-- everything else ------------------------------> web:3000 (Next.js; /api/session and /api/backend are the BFF)
                                                                          '--> api:8000 over the internal network, bearer token from an httpOnly cookie
```

The browser never talks to the API directly (so the API needs no CORS), and the API is never published.

## Controls

| Control                | Behaviour                                                                                                                                                                                                                                                        | Code                                                                                  | Tests                                                                             |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Authentication         | every route outside a reviewed allow-list needs a live session (default deny). The allow-list is `GET /health`, `POST /auth/login`, `POST /auth/refresh`, `POST /billing/webhooks/{provider}` (HMAC), `GET /integrations/{provider}/callback` (single-use state) | `app/api/dependencies.py`                                                             | `test_security_attacks.py`: derived from the OpenAPI schema                       |
| Tenant isolation       | the path's organization id becomes a scope only for members; anything else is 404                                                                                                                                                                                | `get_org_scope`                                                                       | same file: every org-scoped route, two organizations                              |
| Rate limiting          | sliding window per client address (login, refresh, webhook, OAuth callback, generation, execution start) and per account for login; `429` + `Retry-After`, body `{"detail":"rate limit exceeded"}` for every limiter. **In-process**: see limits below           | `app/core/rate_limit.py`, `app/api/rate_limits.py`                                    | `hardening/test_rate_limits.py`, live in `test_prod_stack.py`                     |
| Security headers (API) | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, CSP `default-src 'none'; frame-ancestors 'none'`, `no-store`, CORP `same-origin`, HSTS when `AGENTFLOW_HSTS_ENABLED`, no `Server` header                                                     | `app/core/http_security.py`                                                           | `hardening/test_http_hardening.py`                                                |
| Security headers (web) | CSP (self only, `frame-ancestors 'none'`, `object-src 'none'`, `base-uri`/`form-action` self), `nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, COOP; HSTS from Caddy                                                                                 | `apps/web/lib/securityHeaders.ts`, `next.config.ts`, `infrastructure/proxy/Caddyfile` | `securityHeaders.test.ts`, live                                                   |
| CORS                   | allow-list from `AGENTFLOW_CORS_ALLOWED_ORIGINS`, empty by default, `*` refused in production, no credentials, explicit methods/headers                                                                                                                          | `app/main.py`                                                                         | `test_http_hardening.py`, `test_production_settings.py`, live                     |
| Request size           | 1 MB at the API (declared and streamed bodies, 413), 1 MB at Caddy, 1 MB at the BFF                                                                                                                                                                              | `BodyLimitMiddleware`, Caddyfile, `bodyTooLarge`                                      | `test_http_hardening.py`, `bff-security.test.ts`, live                            |
| CSRF                   | the API is bearer-only (cookies and query tokens are not accepted). The BFF, the only cookie user, sets `httpOnly; SameSite=Strict; Secure; Path=/api` cookies and rejects writes with a foreign `Origin` or `Sec-Fetch-Site: cross-site`                        | `apps/web/lib/server/session.ts`                                                      | `bff-security.test.ts`, `test_security_attacks.py`, live                          |
| SSRF                   | `http.request` allows only listed hosts over https, resolves once and connects to the validated address (DNS rebinding), re-validates every redirect, blocks private/loopback/link-local/metadata/CGNAT/mapped IPv6, caps size and time                          | `packages/tools/.../netguard.py`                                                      | `test_network_safety.py`, `test_ssrf_attack_catalog.py` (encoded IPs, schemes...) |
| OAuth and webhooks     | OAuth `state` is single use, expiring, bound to user and organization; webhook signatures are HMAC-SHA256 over `timestamp.body` with a 5-minute tolerance; an empty secret refuses everything                                                                    | ADR-013/017 code                                                                      | `test_security_attacks.py`, existing ADR-013/017 suites                           |
| Secret leakage         | fixed error bodies, redaction in responses and logs, no query strings in logs, secrets only in files, startup refuses weak secrets                                                                                                                               | see [secrets](secrets.md)                                                             | `test_security_attacks.py` (bodies, OpenAPI, logs), live (logs, `docker inspect`) |
| Container hardening    | non-root, read-only root filesystem, tmpfs scratch, all capabilities dropped, `no-new-privileges`, CPU/memory/PID limits, pinned images (tag + digest), only the proxy publishes a port, data tier on an `internal` network                                      | `docker-compose.prod.yml`, `infrastructure/docker/*`                                  | `test_prod_compose.py`, live                                                      |

## Rate limiter: choice and limits

In-process (a lock-protected sliding-window log per key, bounded to 10,000 keys with least-recently-used eviction), not Redis. Reasons: the production stack has one API container, the limiter then adds no moving part to the request path and is unit-testable with a fake clock. Consequences, stated as limits:

- state is per process: it resets when the API restarts and is **not shared** between replicas (N replicas allow up to N times the limit); scaling the API out needs a shared (Redis) implementation behind the same `hit(key, limit, window)` interface;
- the client address comes from the proxy's `X-Forwarded-For` (rightmost entry, only when `AGENTFLOW_TRUST_FORWARDED_FOR=true`); anyone who can reach the API port directly can spoof it, which is why the API is not published;
- all users behind one NAT share a budget; the login limit is 10/minute per address plus 10/minute per account (guessing one account from many addresses is throttled; the price is that an attacker can also lock a known account out for a minute);
- `/health` is not limited (the container health check calls it every few seconds).

Defaults are in `Settings.rate_limit_*`; limits apply in production by default and are off elsewhere unless `AGENTFLOW_RATE_LIMIT_ENABLED=true`.

## Content-Security-Policy compromise

The web CSP keeps `'unsafe-inline'` for scripts and styles: Next.js emits inline bootstrap scripts and the UI libraries set inline styles. Removing it needs per-request nonces (dynamic rendering of every page). `'unsafe-eval'` is only added for the development server. This is a known limitation, not a finding hidden by the tests.

## Authentication in production

`AGENTFLOW_AUTH_PROVIDER=dev` is refused at startup. Production uses the `local` provider: operator-provisioned users with scrypt-hashed passwords (`secrets/agentflow_local_users`), no self-registration, no password reset, no MFA. It exists so the production stack is usable without a cloud identity provider; a real OIDC provider replaces it behind the same `OidcProvider` interface (ADR-004).
