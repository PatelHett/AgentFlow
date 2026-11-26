# ADR-022: Safe public web fetching

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-012, ADR-019, ADR-021
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

A separate Tool, `web.fetch`, may read any PUBLIC web page: GET only, `http` and `https` only, ports 80 and 443 only, no credentials, no cookies, no userinfo in URLs. The existing `http.request` Tool stays allow-list-only and is not changed. The SSRF guard still blocks private, loopback, link-local, carrier-grade NAT, cloud-metadata and Docker network ranges, so internal compose services are unreachable. DNS is resolved once and the connection is pinned to the validated IP. Every redirect is re-validated. Fetched content is size-, time- and type-limited, converted to plain text with scripts stripped, truncated before it reaches a model, and is Untrusted Content. An organization can switch the Tool off.

## Context

`http.request` (ADR-012) only reaches allow-listed hosts, which suits known APIs but not "read this page the search returned". `agentflow_tools.netguard` already implements the hard parts: scheme, no userinfo, port check, resolution of all addresses, blocking of every non-global address (`ipaddress.is_global`, which covers private, CGNAT, link-local and metadata ranges, with IPv4-in-IPv6, NAT64 and 6to4 unwrapping), and connecting to the validated address (DNS rebinding). `web.fetch` reuses that code with an "any public host" policy instead of an allow-list.

## Alternatives considered

- Widening the `http.request` allow-list to `*`: rejected; it would remove the control that makes POST and authenticated calls safe.
- A headless browser: rejected; executes remote scripts, huge attack surface.
- Fetching through a third-party reader service: rejected; sends URLs (possibly private context) to a third party and needs a key.
- Allowing arbitrary ports: rejected; internal admin services often listen on unusual ports.

## Consequences

- + Agents can read pages without broadening `http.request`.
- + One tested SSRF implementation for both Tools.
- - Fetching is an exfiltration channel (URL paths and query strings leave the platform); mitigated by ADR-031.
- - Some sites block bots or need JavaScript; those pages return little or nothing.

## Scope (requirements)

### Tool

`web.fetch(url)`:

- Read-only; an Egress Tool for ADR-031 (the URL leaves the platform).
- Output: `{final_url, status, content_type, text, truncated, bytes_read, fetched_at}`.

### Request rules

- Method GET only. No request body. No custom headers from the caller. A fixed `User-Agent: AgentFlow-Fetch/1.0`, `Accept` limited to the allowed content types, no `Cookie`, no `Authorization`, no stored cookie jar, no HTTP credentials.
- Scheme `http` or `https`; ports 80 and 443 only; URL with userinfo rejected; maximum URL length 2,048; IDNA hostnames normalised; literal IP hosts are allowed only if public.
- The guard resolves the host once, requires every address to be non-blocked (private, loopback, link-local, CGNAT, multicast, reserved, cloud metadata such as 169.254.169.254, IPv6 unique local, and the Docker network ranges), then connects to the validated IP with the original `Host` header and SNI (rebinding-safe).
- Redirects: at most 3; each hop is fully re-validated (scheme, port, userinfo, resolution, blocked addresses); a redirect from `https` to `http` is refused.
- Response: `Content-Type` must be `text/html`, `text/plain`, `text/xml`, `application/xhtml+xml`, `application/json` or `application/xml`; others are refused (no binary download). Size cap 2 MiB enforced while streaming (reading stops at the cap); `Content-Length` over the cap is refused early. Total time cap 10 s including redirects. Content-Encoding limited to `gzip`/`deflate`/`br` with a decompressed size cap equal to the size cap (decompression-bomb safe).
- Text extraction: HTML is parsed without executing anything; `script`, `style`, `noscript`, `template`, `iframe`, comments and hidden form fields are removed; visible text and link text are kept; whitespace is normalised. JSON and plain text are passed through. The extracted text is truncated to 20,000 characters before reaching the model (Proposed details) and `truncated: true` is set.
- Per-domain rate limit: 10 fetches per minute per registered domain per organization (Proposed details).
- Per-Execution fetch cap: 20.
- Organization switch: an Owner or Admin can disable `web.fetch` for the organization (default enabled; Grants are still required). When disabled, validation reports `MISSING_PERMISSION`-class issues and run time fails with `ToolDenied`.

## Validation rules

Save time: Tool is Granted and not disabled; `url` literal must be a valid `http(s)` URL without userinfo and with an allowed port (a literal that fails is an error; a Reference is checked at run time); Agent publish (ADR-020) requires the Grant.

Run time (in order): organization switch, Grant, per-Execution cap, URL syntax, scheme/port/userinfo, DNS resolution, blocked-address check, per-domain rate limit, connect, redirects (each re-validated), content type, size, time.

## Limits

- Response size: 2 MiB. Time: 10 s total. Redirects: 3. Fetches per Execution: 20. Per-domain: 10 per minute per organization.
- URL length: 2,048. Text returned to the model: 20,000 characters.
- Ports: 80, 443. Methods: GET.
- Concurrent fetches per worker: 20 (Proposed details).

## Failure cases

| Situation | Typed error | State | What the user sees |
| --- | --- | --- | --- |
| Blocked address, port, scheme, userinfo | `FetchBlocked` (a `ToolPermissionError`) | Step FAILED, not retried | "This address is not allowed" (no resolved IP shown) |
| Host does not resolve | `FetchDnsError` | retried per `max_attempts` | Host name |
| Timeout | `FetchTimeout` | retried, then FAILED | 10 s limit |
| Too large | `FetchTooLarge` | Step FAILED | Limit 2 MiB |
| Disallowed content type | `FetchUnsupportedContent` | Step FAILED | Type returned |
| Too many redirects or unsafe redirect | `FetchRedirectError` | Step FAILED | Hop count |
| HTTP 4xx/5xx | `FetchHttpError` (status) | 5xx retryable, 4xx not | Status code |
| Fetch cap or rate limit | `FetchLimitExceeded` | Step FAILED, not retried | Which limit |
| Disabled for organization | `ToolDenied` | Step FAILED | Ask an Admin |

Inside an Agent the error is returned to the model as a Tool result and recorded on the Tool call.

## Security considerations

- Fetched pages are Untrusted Content (ADR-031): hidden text, comments and instruction-like phrases can try to steer the Agent. Content is delimited and labelled, rendered as plain text everywhere, and never executed.
- Rebinding: validation and connection use the same resolved address. Redirects cannot reach internal hosts because each hop is re-validated. IPv4-in-IPv6 and numeric host tricks (decimal, octal, hex) are normalised by the IP parser and blocked.
- Internal compose services (Postgres, Redis, Temporal, API, SearXNG, Ollama) live on private ranges and by name resolve to private addresses, so they cannot be fetched. The worker's network policy should additionally deny egress to the compose network from the fetch client where possible (defence in depth, ADR-018).
- Exfiltration: a URL can encode private data. `web.fetch` is an Egress Tool: the ADR-031 separation rule applies to Agents holding Private Data. The audit log records every URL (redacted).
- No credentials, cookies or custom headers: a fetch can never use an organization's Connection.
- The backend enforces all limits independent of prompts. The model supplies only a URL string.

## Related ADRs

ADR-012 (`http.request`, netguard, registry), ADR-016 (audit, redaction), ADR-018 (network policy), ADR-019 (Web Fetch Preset), ADR-020, ADR-021 (search returns URLs), ADR-031 (Untrusted Content, egress rule), ADR-032 (inspector shows truncation).

## Acceptance tests

- [x] Public host fetch succeeds against a local stub server mapped through a test resolver; no real internet is used.
- [x] Rejected: `file:`, `ftp:`, `gopher:`, URL with userinfo, ports other than 80/443, non-GET.
- [x] Rejected: loopback, `10/8`, `172.16/12`, `192.168/16`, `169.254.169.254`, `100.64/10`, IPv6 `::1`, `fc00::/7`, `fe80::/10`, IPv4-mapped IPv6, a Docker network name.
- [x] DNS rebinding: a resolver that returns a public address then a private one connects only to the first; the second answer is never used.
- [x] Redirect to a private address or to `http` from `https` is refused; the 4th redirect is refused.
- [x] Response over 2 MiB, slow response over 10 s, decompression bomb and disallowed content type are rejected.
- [x] Scripts, styles and hidden content are stripped; output truncated at the model cap with `truncated: true`.
- [x] Per-Execution cap (21st fetch fails) and per-domain rate limit enforced.
- [x] Organization switch disables the Tool; `http.request` behaviour and tests are unchanged.
- [ ] Fetched text appears in prompts only inside Untrusted Content delimiters; injection corpus (ADR-031) passes. _NOT met here: prompt delimiting and the injection corpus are ADR-031 work. This ADR only delivers the output side (`trust: untrusted`, `source: web`, size-capped, control-character-stripped)._

## Proposed details (APPROVED by the owner; implemented as written)

- 20,000-character text cap, 10 per minute per domain, 20 concurrent fetches per worker, allowed content-type list and the `Accept` header, decompression handling.
- Default of the organization switch (enabled) and the settings location (organization settings, Owner/Admin).
- Error names `FetchBlocked`, `FetchDnsError`, `FetchTimeout`, `FetchTooLarge`, `FetchUnsupportedContent`, `FetchRedirectError`, `FetchHttpError`, `FetchLimitExceeded`.

## Notes

- `is_global` treats everything not globally routable as blocked; this includes the documentation and benchmarking ranges, which is intended.
- JavaScript-rendered pages are out of scope by design.
- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

Built in `packages/tools` only. The existing `http.request` tool and its allow-list behaviour are unchanged.

- **Files.** `web_fetch.py` (tool, policy, errors, limiter, bounded decoder), `web_extract.py` (HTML to text, control-character stripping), `tests/test_web_fetch.py`. Registered in `builtin.py` (`BUILTIN_TOOL_NAMES`, `BuiltinDependencies.web_fetch_policy`, `web_fetch_limiter`), exported from `agentflow_tools`.
- **netguard reuse.** One new field, `HttpPolicy.allow_any_public_host` (default `False`). When true the host allow-list is skipped; scheme, userinfo, port, numeric-host and every-resolved-address checks are the same code `http.request` uses. `web.fetch` builds a policy with schemes `http`/`https`, ports 80/443 and that flag.
- **Pinning.** The first URL and every redirect hop go through `validate_destination` (one resolution each), and the request goes to the validated address with the original `Host` header and SNI. A fresh `httpx.AsyncClient` per fetch (`trust_env=False`, no cookies), so no cookie jar or proxy survives.
- **Errors.** `FetchBlocked` (a `ToolPermissionError`, message "This address is not allowed", never the resolved IP), `FetchDnsError` and `FetchTimeout` (retryable), `FetchTooLarge`, `FetchUnsupportedContent`, `FetchRedirectError` (also used for a redirect target the guard refuses), `FetchHttpError(status)` (retryable for 5xx only), `FetchLimitExceeded`. Organization switch off: the runner's existing `ToolPermissionError` (the worker maps it to `ToolDenied`). The names break ruff N818 (no `Error` suffix); each carries a `noqa` because the ADR fixes the names.
- **Decompression.** Raw bytes are read with `aiter_raw` and decoded by a bounded `zlib.decompressobj` (`max_length`), so a bomb is cut at 2 MiB of OUTPUT. `br` is not advertised or accepted: no Brotli decoder is installed and adding a dependency was out of scope.
- **Extraction.** Standard-library `html.parser`, no new dependency. Dropped: `script`, `style`, `noscript`, `template`, `iframe`, `object`, `embed`, comments, elements with `hidden`, `aria-hidden="true"` or inline `display:none`/`visibility:hidden`, and `input type=hidden`. Control characters and zero-width/bidi characters are removed. `text/xml` and `application/xml` use the same extractor; JSON and plain text are only cleaned.
- **Limits.** `WebFetchLimiter` holds the per-Execution count (20, counted before validation so blocked attempts count), the per-registered-domain window (10 per minute per organization, counted per hop after DNS and the blocked check) and a semaphore for 20 concurrent fetches (waiting inside the 10 s budget).
- **Organization switch.** The existing tool Grant (`PUT`/`DELETE /organizations/{org}/tools/web.fetch`). No new table or setting.
- **Integration points (for the lead).**
  - ADR-031: `WebFetchOutput` has constant markers `trust: "untrusted"` and `source: "web"`. The prompt builder must wrap `text` in `<untrusted source="web">`. `ToolSpec` has NO egress field, so `web.fetch` is not declared as egress in metadata; ADR-031's separation rule must list `WEB_FETCH_TOOL_NAME` (`"web.fetch"`) as an Egress Tool until such a field exists. Acceptance item 10 depends on ADR-031.
  - ADR-019: only the tool, its input/output models and registration exist. No editor palette preset.
  - ADR-020: publish-time Grant check uses the normal `MISSING_PERMISSION` path for `web.fetch`.
  - ADR-021: search results are URLs; an agent passes them to `web.fetch` through the normal runner.
  - `docs/adr/README.md` status row for 022 was NOT edited (adjacent rows are edited by sibling branches); the lead should set it to "Implemented (pending approval)" when merging.

## Test results

Run in this worktree (Postgres localhost:5433, dev Temporal 7233, no live credentials, no real internet in tests):

- `uv run pytest packages/tools/tests`: 296 passed (74 of them new in `test_web_fetch.py`; the existing `http.request` tests are untouched and pass).
- Mutation check (a guard removed, `test_web_fetch.py` must fail): private-address blocking, https-to-http refusal, decompressed-size cap, content-type check, script stripping, hidden-content stripping, per-Execution cap, per-domain limit, truncation flag and a second DNS lookup were all caught. The redirect-count guard survived only because it duplicated the loop bound; the duplicate was removed.
- `uv run pytest` (whole repo with DB tests): 1432 passed, 1 xfailed (pre-existing, deferred), 1 failed: `test_simultaneous_fires_cannot_overshoot_the_plan` (scheduling quota, unrelated to this change). It passed when rerun alone (13 passed); the shared dev database and Temporal were being used by other agents at the same time.
- `uv run pytest apps/api -q` with a copied `.env`: 558 passed.
- `ruff check .`, `ruff format --check .`: clean. Both `mypy` runs from `make typecheck`: no issues (262 and 76 source files). `lint-imports`: 11 kept, 0 broken. `pnpm lint`, `pnpm typecheck`, `pnpm check:cycles`: clean. `pnpm test`: 17 + 169 passed.
- Live smoke fetch (the one allowed): `https://example.com` through the real tool with the real resolver and transport returned `status 200`, `content_type text/html`, `bytes_read 577`, `truncated false`, text starting "Example Domain", `trust: untrusted`. `http://localhost/` through the same real resolver was refused with `FetchBlocked`.

## Known limitations

- **Wave 1 integration.** `web.fetch` now declares `egress=True` (the earlier note that `ToolSpec` has no such field is obsolete) and its output reaches an Agent in an `<untrusted source="web">` block; the separation rule therefore covers it.

- Per-Execution counts, per-domain windows and the concurrency limit live in worker process memory. Several worker processes each enforce their own counters, and a restart resets them (a Postgres or Redis counter would be needed for a global limit).
- "Registered domain" is the last two labels (three for common `co.uk`-style suffixes), not a Public Suffix List, so some hosts under unusual suffixes share one rate-limit bucket.
- Brotli (`br`) responses are refused (no decoder installed); sites that insist on `br` are unreachable, but the request advertises only `gzip, deflate`.
- Pages that need JavaScript return little or nothing (by design). Sites that block bots return 4xx/5xx.
- The worker's network policy is not changed by this ADR; egress denial to the compose network (defence in depth, ADR-018) is not added.
- Redirect hops each count toward the per-domain rate limit, and each costs one DNS resolution.
- The ADR-031 prompt delimiting and injection corpus (acceptance item 10) are not part of this change; the tool only labels its output.

## Completion record

- Commit hash: tip of branch `adr/022-web-fetch` (the commit that contains this text)
- Result: READY (acceptance item 10 depends on ADR-031 and is left unticked)
