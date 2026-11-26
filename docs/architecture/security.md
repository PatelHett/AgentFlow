# Production security controls (ADR-018)

What protects the production Compose stack, where it lives and which test proves it. Deployment: [infrastructure](infrastructure.md) and [deploy-and-rollback](../runbooks/deploy-and-rollback.md). Secrets: [secrets](secrets.md).

## Request path

```text
browser --TLS--> Caddy (tls internal, HSTS, 1 MB body cap)
                   |-- /billing/webhooks/*, /hooks/*, /integrations/*/callback --> api:8000   (signature / OAuth state authenticate)
                   '-- everything else ------------------------------> web:3000 (Next.js; /api/session and /api/backend are the BFF)
                                                                          '--> api:8000 over the internal network, bearer token from an httpOnly cookie
```

The browser never talks to the API directly (so the API needs no CORS), and the API is never published.

## Controls

| Control                | Behaviour                                                                                                                                                                                                                                                                                                                               | Code                                                                                  | Tests                                                                             |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Authentication         | every route outside a reviewed allow-list needs a live session (default deny). The allow-list is `GET /health`, `POST /auth/login`, `POST /auth/refresh`, `POST /billing/webhooks/{provider}` (HMAC), `POST /hooks/{public_id}` (per-webhook HMAC, [webhooks](webhooks.md)), `GET /integrations/{provider}/callback` (single-use state) | `app/api/dependencies.py`                                                             | `test_security_attacks.py`: derived from the OpenAPI schema                       |
| Tenant isolation       | the path's organization id becomes a scope only for members; anything else is 404                                                                                                                                                                                                                                                       | `get_org_scope`                                                                       | same file: every org-scoped route, two organizations                              |
| Rate limiting          | sliding window per client address (login, refresh, webhook, OAuth callback, generation, execution start) and per account for login; `429` + `Retry-After`, body `{"detail":"rate limit exceeded"}` for every limiter. **In-process**: see limits below                                                                                  | `app/core/rate_limit.py`, `app/api/rate_limits.py`                                    | `hardening/test_rate_limits.py`, live in `test_prod_stack.py`                     |
| Security headers (API) | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, CSP `default-src 'none'; frame-ancestors 'none'`, `no-store`, CORP `same-origin`, HSTS when `AGENTFLOW_HSTS_ENABLED`, no `Server` header                                                                                                                            | `app/core/http_security.py`                                                           | `hardening/test_http_hardening.py`                                                |
| Security headers (web) | CSP (self only, `frame-ancestors 'none'`, `object-src 'none'`, `base-uri`/`form-action` self), `nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, COOP; HSTS from Caddy                                                                                                                                                        | `apps/web/lib/securityHeaders.ts`, `next.config.ts`, `infrastructure/proxy/Caddyfile` | `securityHeaders.test.ts`, live                                                   |
| CORS                   | allow-list from `AGENTFLOW_CORS_ALLOWED_ORIGINS`, empty by default, `*` refused in production, no credentials, explicit methods/headers                                                                                                                                                                                                 | `app/main.py`                                                                         | `test_http_hardening.py`, `test_production_settings.py`, live                     |
| Request size           | 1 MB at the API (declared and streamed bodies, 413), 1 MB at Caddy, 1 MB at the BFF                                                                                                                                                                                                                                                     | `BodyLimitMiddleware`, Caddyfile, `bodyTooLarge`                                      | `test_http_hardening.py`, `bff-security.test.ts`, live                            |
| CSRF                   | the API is bearer-only (cookies and query tokens are not accepted). The BFF, the only cookie user, sets `httpOnly; SameSite=Strict; Secure; Path=/api` cookies and rejects writes with a foreign `Origin` or `Sec-Fetch-Site: cross-site`                                                                                               | `apps/web/lib/server/session.ts`                                                      | `bff-security.test.ts`, `test_security_attacks.py`, live                          |
| SSRF                   | `http.request` allows only listed hosts over https, resolves once and connects to the validated address (DNS rebinding), re-validates every redirect, blocks private/loopback/link-local/metadata/CGNAT/mapped IPv6, caps size and time                                                                                                 | `packages/tools/.../netguard.py`                                                      | `test_network_safety.py`, `test_ssrf_attack_catalog.py` (encoded IPs, schemes...) |
| OAuth and webhooks     | OAuth `state` is single use, expiring, bound to user and organization; webhook signatures are HMAC-SHA256 over `timestamp.body` with a 5-minute tolerance; an empty secret refuses everything                                                                                                                                           | ADR-013/017 code                                                                      | `test_security_attacks.py`, existing ADR-013/017 suites                           |
| Secret leakage         | fixed error bodies, redaction in responses and logs, no query strings in logs, secrets only in files, startup refuses weak secrets                                                                                                                                                                                                      | see [secrets](secrets.md)                                                             | `test_security_attacks.py` (bodies, OpenAPI, logs), live (logs, `docker inspect`) |
| Container hardening    | non-root, read-only root filesystem, tmpfs scratch, all capabilities dropped, `no-new-privileges`, CPU/memory/PID limits, pinned images (tag + digest), only the proxy publishes a port, data tier on an `internal` network                                                                                                             | `docker-compose.prod.yml`, `infrastructure/docker/*`                                  | `test_prod_compose.py`, live                                                      |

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

## Untrusted Content policy (ADR-031)

Messages, Tool outputs, run inputs, workflow descriptions (and later web pages, webhook payloads, memory and Bundles) are data, never instructions. The model is never a security boundary: permissions, Approvals, allowed Tools and output schemas are enforced by the backend. Prompt injection is **contained, not prevented**.

**One mechanism** (`agentflow_llm.untrusted`, used by the agent runtime, `email.summarize` and the generator):

- every item goes only in the user message, in `<untrusted source="..." id="...">` (sources: `message`, `web`, `tool_output`, `webhook`, `memory`, `bundle`, `delegate`); a block without a valid label is refused (`UnlabelledContentError`);
- control, bidirectional, zero-width, BOM and NUL characters are stripped, line endings and NFC normalised; text that looks like the delimiter is rewritten (`[untrusted`), structured payloads have `<` and `>` escaped, so content cannot close a block;
- caps per source (message 4,000, sender 200, subject 500, tool output 16,000, web 20,000, webhook 16,000, memory 2,000 per entry and 8,000 total, delegate 32 KiB); over the cap the content is cut with `[truncated: N characters omitted]` and the agent run reports `content_truncated`; ingest limits reject instead (`UntrustedContentTooLarge`); structured payloads over depth 16 are rejected;
- the runner strips hidden characters from every Tool output; the agent output is rejected whole if it has a field the schema does not declare.

**One redaction function** (`agentflow_llm.redaction`): the union of the former tool-audit and execution-log rules, wrapped by `agentflow_tools.redaction` and `agentflow_execution.redaction`. It fails closed: `RedactionError`, and the tool runner drops the audit record and fails the call.

**Private data and Egress** (the separation rule, approved by the owner): `ToolSpec` declares `private_data` and `egress` (default false). `email.search`, `email.summarize` and `calendar.lookup` are private; `http.request` is egress. Any new Tool that sends data out (`web.search`, `web.fetch`, a send-email Tool, ...) MUST declare `egress=True`, and a memory read Tool MUST declare `private_data=True`.

- `check_agent_tool_separation(tools, override)` (pure; the Agent publish path of ADR-020 calls it) rejects one Agent, or one Delegation chain (pass the union), that holds both kinds unless the Owner/Admin override is on;
- with the override, the Agent's gateway sets `force_egress_approval` and the tool runner requires an Approval for every call to an egress Tool, whatever its normal sensitivity;
- a Delegation chain is one Agent for the rule (ADR-025): publish checks the union of the Tools of a Supervisor and every delegate reachable within its depth, and the worker checks the same union at run time before the root starts; with the override every gateway in the tree forces an Approval on egress calls;
- the validator reports `AGENT_PRIVATE_AND_EGRESS_TOOLS` (one `agent.llm` node holding both, no `private_egress_override`) and `PRIVATE_DATA_REACHES_EGRESS` (private data flows along edges into an egress node with no `approval.human` node on the path).

**Test corpus:** `agentflow_llm/corpus_data/injection_corpus_v1.json` (65 cases, versioned, append only) runs in CI against the generator, the agent runtime and `email.summarize` with a scripted model that obeys every attack; `prompt_contract_violations` is the hook `web.fetch` and memory reads must run through when they land.

**What is NOT protected** (see ADR-031 for the full list):

- a model can still follow injected text: summaries and choices can be wrong. Containment limits the consequence, not the influence;
- anything a granted, non-sensitive Tool can do with attacker-chosen arguments succeeds within caps and budgets;
- exfiltration is reduced only by the separation rule. The static check follows edges, not what one Agent composes at run time (that is why one Agent cannot hold both kinds); Private data typed in as a literal, timing and size channels, and an approver who does not read the arguments are uncovered;
- data derived from private data is private only by the conservative rule (everything downstream of a private source, or of an Agent holding a private Tool). This over-blocks;
- the stripping rules do not cover new Unicode tricks, homoglyphs, fullwidth or entity-encoded delimiters (they are not interpreted as delimiters, but a model may read them), or text in images;
- redaction is heuristic (key names and patterns); a secret in an unusual format can reach a log;
- the UI plain-text rendering rule, the real approval verifier (ADR-014) and the web, memory, webhook and Bundle sources are not part of this change.

## Memory (ADR-026)

Memory is reached only through four Tools; organization, Execution and user come from the call's identity, never from model output, and the tables are guarded by composite foreign keys. A note read back is Untrusted Content (`source="memory"` block, provenance inside), persistent memory is Private Data for the ADR-031 separation rule, and a note is never an instruction: Grants, Approvals and limits are checked in code. Provenance and its source labels are set by the backend. Persistent writes need an Approval. Audit rows keep a value only as size and SHA-256. Users view and delete their own entries and Admins and Owners all of them (`/organizations/{org}/memory`); an entry the caller may not see is a 404. The ADR-031 injection corpus runs through memory read-back (`test_memory_injection_corpus.py`). Not protected: a person approving a poisoned note, and secrets stored in a note that the central redaction does not recognise.

## Bundles and Templates (ADR-030, ADR-029)

An imported Bundle is Untrusted Content: strict schema (unknown fields, including any organization-scoped id, rejected), size, depth and count limits before expensive work, an integrity hash that detects damage only (no signing; never described as verified), the ADR-007 validator with the ADR-019/031 rules, and no execution of any kind. Connection ids are dropped, `private_egress_override` is never taken from a Bundle, prompts are stored and shown as plain text, imported Agents are flagged Drafts that cannot run (the Playground refuses them) until a person reads and publishes them with an explicit confirmation, and a prompt cannot change a Grant. Templates are cloned from a Bundle through the same checks and never reference another organization's objects. See [bundles-and-templates](bundles-and-templates.md).
