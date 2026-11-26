# ADR-028: Webhook triggers

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-004, ADR-005, ADR-011, ADR-013, ADR-015, ADR-016, ADR-017
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Add a new Trigger type: an incoming webhook. A Workflow gets a webhook with an unguessable public URL id and a per-webhook secret of at least 32 random bytes. The secret is shown ONCE (at creation or rotation), is stored ENCRYPTED with the ADR-013 credential cipher, and can be rotated with a defined overlap window during which the old secret is still valid. Callers sign `timestamp.body` with HMAC-SHA256 and send the timestamp and the signature in two headers. A bearer token in the URL or in a header is not used.

Verification is constant-time, the timestamp tolerance is 5 minutes, and every signed request is claimed atomically (a unique-constraint insert) so it is processed at most once. Idempotency keys are scoped to the individual webhook and kept for 24 hours. The body is JSON only and at most 256 KiB, and each webhook has a rate limit (default 60 per minute). An Organization has a limit on its number of webhooks.

An accepted request goes through the normal execution path: quotas (ADR-017), observability (ADR-016) and audit. The JSON payload becomes the output (`payload`) of the webhook trigger Node and is Untrusted Content (ADR-031). The response is `202` with the Execution id and does not wait for the run. Secrets and signatures are never logged. Any authentication failure is one generic `401` that does not reveal which check failed. A disabled webhook behaves as not found.

## Context

Today an Execution starts from a person (`POST /executions`, "run now") or from a schedule (ADR-015). External systems (a form, a CRM, a CI job, another service) cannot start a Workflow. The Glossary already defines a Trigger as "a person, a schedule, or an incoming webhook", so this ADR supplies the third kind.

An unauthenticated public endpoint that starts billable, side-effecting work is a high-risk surface. It must be authenticated per request, resistant to replay and flooding, bounded in size, and must never become an oracle about secrets.

### Facts found in the code

- `TriggerType` in `apps/api/app/models/enums.py` is `manual`, `schedule`, `event`, and the `workflow_executions.trigger_type` CHECK is generated from it. `event` is unused. `ExecutionService.launch` hardcodes `trigger_type=manual` in both the row and the `ExecutionRequest`, so a webhook start needs `launch` to take the trigger type as a parameter.
- The workflow schema has only the trigger Nodes `trigger.manual` and `trigger.schedule`, so a webhook trigger Node (`trigger.webhook`) is new.
- Executions are started and quota-admitted in `ExecutionService.launch`: `QuotaService.admit_execution()` locks the subscription row, the row and an `execution.started` audit entry are committed, and only then is the Temporal workflow started (a dispatch failure marks the row `FAILED` with `DispatchFailed`). `launch` records `created_by_id` from the authenticated scope; a webhook has no user, and the database allows no creator (`users |o--o{ workflow_executions`), so the creator is empty and the webhook id is recorded instead.
- Billing webhooks (ADR-017, `billing_provider.py`, `billing_webhooks.py`) use one header `X-Billing-Signature: t=<unix>,v1=<hex>`, HMAC-SHA256 over `"<t>." + raw body`, `hmac.compare_digest`, a 300 s tolerance, a 64 KB cap, and idempotency by a unique `(provider, event_id)` insert in the same transaction as the change. They answer `400` (not `401`) and check the MAC before the timestamp, with distinct messages (`missing signature`, `bad signature`, `stale signature`). ADR-028 reuses the HMAC format idea and the unique-insert idempotency but deliberately differs: a generic `401`, no distinct messages, and all conditions evaluated in constant time (see Validation rules).
- The ADR-013 cipher is `CredentialCipher` (`packages/integrations/src/agentflow_integrations/crypto.py`): Fernet, key ids from `AGENTFLOW_ENCRYPTION_KEYS`, first key encrypts, `encrypt_text` returns ciphertext plus the key id, `decrypt_text` takes both. HMAC verification needs the secret itself, so a one-way hash (as used for OAuth `state`) cannot be used; reversible encryption is required.
- Roles and permissions (`apps/api/app/services/authorization.py`) are default-deny, and `integrations:manage` is held by Admin and Owner only. A matching new permission is needed here.

## Alternatives considered

- **Bearer token (in the URL or an `Authorization` header):** rejected. A token travels in every request, so it leaks into access logs, proxies, browser history and error reports, and anyone who captures one request can replay it forever. A signature over a fresh timestamp and the body binds the credential to one request.
- **Signature over the body only, no timestamp:** rejected; a captured request would be replayable indefinitely.
- **Storing only a hash of the secret:** rejected; HMAC verification needs the key. The secret is encrypted (ADR-013 cipher) instead.
- **Unauthenticated URL with only an unguessable id:** rejected; URLs leak, and an id is not an authentication factor.
- **IP allow-lists as the only control:** rejected; callers are often behind shared or changing addresses. It may be added later on top.
- **Waiting for the run and returning its result (synchronous):** rejected; runs can last minutes and would hold connections open under load.

## Consequences

- + External systems can start Workflows with a standard, widely understood signing scheme.
- + A leaked URL alone is useless; a captured request is useless after 5 minutes and after first use.
- + The same quota, audit and observability path as every other Execution.
- - Callers must implement signing. A helper script and a curl recipe are documented below.
- - The secret must be stored reversibly (encrypted), so a database plus encryption key compromise exposes it.
- - Rotation needs an overlap period during which two secrets are valid.
- - A new Trigger type touches the schema, the database CHECK, the editor palette and `launch`.

## Scope (requirements)

### Webhook object

A webhook belongs to one Organization and one Workflow, and starts that Workflow. Conceptual tables (no migration is written here; ADR-003 conventions apply: `organization_id` on every table, constraints for invariants):

`webhooks`

| Field | Meaning |
| --- | --- |
| `id` | uuid, primary key |
| `organization_id` | owner; every query is scoped by it |
| `workflow_id` | the Workflow started |
| `workflow_version_id` | nullable; null means "the latest Workflow Version at delivery time" |
| `name` | human label, unique among live webhooks of the Organization |
| `public_id` | unguessable URL id, unique across the platform |
| `encrypted_secret`, `encryption_key_id` | current secret as ADR-013 ciphertext and the key id that sealed it |
| `previous_encrypted_secret`, `previous_key_id`, `previous_valid_until` | the old secret during the rotation overlap; all null otherwise |
| `disabled_at` | null when enabled |
| `deleted_at` | soft delete |
| `created_by_id`, `created_at`, `rotated_at`, `last_delivery_at` | bookkeeping |

`webhook_deliveries` (the atomic claim, and the idempotency record)

| Field | Meaning |
| --- | --- |
| `id` | uuid |
| `organization_id`, `webhook_id` | scope |
| `replay_key` | SHA-256 of the request's timestamp header plus signature header; unique together with `webhook_id` |
| `idempotency_key_hash` | SHA-256 of the caller's idempotency key; nullable; unique together with `webhook_id` when present |
| `request_hash` | SHA-256 of the raw body, to detect a reused idempotency key with a different body |
| `execution_id` | the Execution created |
| `received_at`, `expires_at` | the row is purged after `expires_at` |

`workflow_executions` gains a nullable `webhook_id` (like `schedule_id`, ADR-015) and the `trigger_type` CHECK gains the value `webhook`.

### Trigger Node

A new Node type `trigger.webhook` (category `trigger`) with no inputs and one output port `payload` (type `object`). It is an entry Node like the other triggers. A webhook can only be created for a Workflow whose target Workflow Version contains exactly one `trigger.webhook` Node.

### URL, secret and headers

- Endpoint: `POST /hooks/{public_id}`. It is public and authenticated by signature, not by bearer token (like the billing webhook route, it is listed as an exception in the "every route requires authentication" test).
- `public_id`: 24 random bytes from a CSPRNG, base64url without padding (32 characters).
- Secret: at least 32 random bytes from a CSPRNG, presented as `afwh_` plus base64url without padding (43 characters for 32 bytes). The exact presented string, as UTF-8 bytes, is the HMAC key. It is shown once, in the response to create or rotate, and can never be retrieved again (there is no "reveal" endpoint; losing it means rotating).
- Request headers:

| Header | Value |
| --- | --- |
| `Content-Type` | `application/json` (a charset parameter of `utf-8` is accepted) |
| `X-AgentFlow-Timestamp` | Unix time in whole seconds, decimal digits only (for example `1764100000`) |
| `X-AgentFlow-Signature` | `v1=<hex>`, where `<hex>` is the lowercase hexadecimal HMAC-SHA256 |
| `Idempotency-Key` | optional; see Limits |

- The signed string is the ASCII timestamp digits, a single `.` (0x2E) and the raw request body bytes, exactly as sent: `timestamp + "." + body`. The signature is `v1=` followed by `HMAC_SHA256(secret, timestamp + "." + body)` in hex. Callers must sign the bytes they send, not a re-serialized copy. The prefix `v1` lets the scheme change later; only `v1` exists.

Worked example (a fixed illustration; the secret is a documentation value, not a real one):

```text
secret    = afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG
timestamp = 1764100000
body      = {"order_id":"A-1001","total":42}
signed    = 1764100000.{"order_id":"A-1001","total":42}
signature = v1=HMAC_SHA256_HEX(secret, signed)
```

```bash
SECRET='afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG'
TS=1764100000
BODY='{"order_id":"A-1001","total":42}'
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')
echo "v1=$SIG"
```

The implementation's tests include this exact vector with the digest computed by the reference implementation; the digest is intentionally filled in by the implementation, not guessed here.

### Secret storage and rotation

- On create or rotate the API generates the secret, encrypts it with `CredentialCipher.encrypt_text`, stores the ciphertext and key id, returns the plaintext once, and does not keep it. Verification decrypts it in memory for the length of one request. Key rotation of the cipher works as in ADR-013 (re-sealed when next written).
- Rotation: `POST .../webhooks/{id}/rotate` creates a new current secret. The previous secret moves to `previous_*` and stays valid until `previous_valid_until`, which is rotation time plus the overlap window of 24 hours. Both secrets are accepted during the overlap; afterwards only the new one. Rotating again before the window ends replaces `previous_*` (the older secret is dropped at once). An Admin or Owner may end the overlap early with `rotate` and `overlap_seconds = 0` ("rotate now, no overlap", used after a leak).
- Disabling a webhook ends all of its secrets' usefulness at once (it behaves as not found); re-enabling restores the current secret and any unexpired previous one.

### Request processing order

1. Resolve `public_id`. Unknown, deleted, disabled, or belonging to an archived Workflow: `404`, same body for all.
2. Body size cap and content type: over 256 KiB is `413` (read with a streaming limit; never buffer more than the cap plus one chunk); a Content-Type other than JSON is `415`.
3. Authenticate (below). Any failure is the single generic `401`.
4. Per-webhook rate limit (`429`).
5. Parse the JSON body (`400` on failure) and check the payload rules.
6. In one transaction: claim the replay key (unique insert), handle the idempotency key, run quota admission (ADR-017), create the Execution row and the audit entry, commit.
7. Dispatch to Temporal after the commit, exactly as `launch` does today. Respond `202`.

Steps 1 and 2 reveal nothing about secrets. Step 3 runs before any work that costs money or state.

### Response

`202 Accepted`, body `{"execution_id": "<uuid>", "status": "PENDING"}`, and the header `X-Trace-Id` (ADR-016). The status can be followed through the normal Execution API; the webhook caller does not wait for the run and receives no result.

### Trigger payload

The verified JSON body is stored as the Execution input and becomes the output of the `trigger.webhook` Node as `payload`. Downstream Nodes read it through References (`{{ nodes.<trigger id>.output.payload.<field> }}`, ADR-019). Request headers are not exposed to the Workflow. The payload is Untrusted Content (ADR-031): it is data to analyse, never instructions, and is labelled as such wherever it reaches an Agent or a Tool argument.

### Management API and permissions

Under `/organizations/{org}/webhooks`:

| Method and path | Purpose | Roles |
| --- | --- | --- |
| `POST /webhooks` | create (returns the URL and the secret once) | Admin, Owner |
| `GET /webhooks`, `GET /webhooks/{id}` | list, view (never the secret; shows URL, state, `previous_valid_until`, `last_delivery_at`) | Viewer, Editor, Admin, Owner |
| `POST /webhooks/{id}/rotate` | rotate (returns the new secret once) | Admin, Owner |
| `POST /webhooks/{id}/disable`, `/enable` | disable, enable | Admin, Owner |
| `DELETE /webhooks/{id}` | soft delete | Admin, Owner |

New permissions: `webhooks:read` (all roles) and `webhooks:manage` (Admin and Owner), following `integrations:read` and `integrations:manage` (ADR-013). Per ADR-004, Editors can view webhooks but cannot create, rotate, disable or delete them; Viewers likewise can only view. Another Organization's webhook is `404`. Only the Admin or Owner who created or rotated a webhook sees its secret, once.

### Audit entries

Written to the append-only `audit_logs` table (ADR-003), never containing a secret, a signature or a payload:

| Action | When | Details |
| --- | --- | --- |
| `webhook.created` | create | `webhook_id`, `workflow_id`, `name` |
| `webhook.secret_rotated` | rotate | `webhook_id`, `overlap_seconds` |
| `webhook.disabled`, `webhook.enabled` | state change | `webhook_id` |
| `webhook.deleted` | delete | `webhook_id` |
| `execution.started` | accepted delivery | `webhook_id`, `trace_id`; no actor user (the webhook is the principal) |
| `webhook.delivery_rejected` | authenticated request refused after step 3 (400, 402, 429 quota) | `webhook_id`, `reason` |

Unauthenticated failures (404, 413, 401, rate limit 429) are counted as metrics but not written to the audit log, so an attacker cannot fill it.

## Validation rules

Create and update:

- The Workflow exists in the same Organization, is not archived, and its target Workflow Version has exactly one `trigger.webhook` Node.
- `name`: 1 to 100 characters, unique among the Organization's live webhooks.
- If `workflow_version_id` is given it belongs to that Workflow.
- The Organization has fewer than the webhook limit (see Limits), counting disabled webhooks and not counting deleted ones.

Delivery (all authentication checks are evaluated, in constant time, before the single outcome is chosen):

- `X-AgentFlow-Timestamp` is present, 1 to 12 ASCII digits, and parses as an integer; `|now - timestamp| <= 300` seconds (stale and far-future are both refused).
- `X-AgentFlow-Signature` is present, at most 256 characters, in the form `v1=` plus exactly 64 lowercase hex characters.
- The computed `HMAC_SHA256(secret, timestamp + "." + raw_body)` equals the supplied digest, compared with `hmac.compare_digest` on equal-length byte strings. During an overlap the digest is computed for both the current and the unexpired previous secret and both comparisons always run (no early return), so timing does not reveal which secret matched or whether a previous one exists.
- When the headers are missing or malformed, the code still runs a dummy HMAC with a fixed key so the failing path costs about the same as a bad signature. The timestamp window and the MAC are both always evaluated; the outcome is only "all valid" or the generic `401`.
- The replay claim insert succeeds (see Limits for retention).
- `Content-Type` is `application/json`; the body is valid UTF-8 JSON, parseable without duplicate keys, with the payload rules below.

Payload rules: the top-level JSON value is an object; nesting depth at most 32; no more than 10,000 keys in total. Anything else is `400`.

## Limits

| Limit | Value |
| --- | --- |
| Body size | 256 KiB (262,144 bytes), JSON only |
| Timestamp tolerance | 300 s (5 minutes), both directions |
| Replay-claim retention | 10 minutes (twice the tolerance, so a claim outlives the window in which its signature could be valid) |
| Idempotency key | optional header `Idempotency-Key`, 1 to 128 characters of `A-Za-z0-9._:-`; scoped to the webhook; retained 24 hours |
| Rate limit | 60 requests per minute per webhook by default (fixed one-minute window, counted per webhook, not per caller); configurable per webhook between 1 and 600 |
| Webhooks per Organization | 25 (all plans), counting live webhooks, including disabled ones |
| Rotation overlap | 24 hours default; `overlap_seconds` may be set from 0 to 604,800 (7 days) |
| Secret | at least 32 random bytes |
| Signature header | at most 256 characters; timestamp header at most 12 digits |
| Payload shape | top-level object, depth at most 32, at most 10,000 keys |
| Concurrency and monthly runs | the ADR-017 plan limits, unchanged |

## Failure cases

Every response body is JSON `{"detail": "...", "code": "..."}` and never includes the secret, the signature or the payload.

| Condition | HTTP status | Result recorded |
| --- | --- | --- |
| `public_id` unknown, deleted, disabled, or Workflow archived | `404` `not_found` | nothing; metric only |
| Body over 256 KiB (by `Content-Length` or while streaming) | `413` `payload_too_large` | nothing; the rest of the body is not read |
| Content-Type is not JSON | `415` `unsupported_media_type` | nothing |
| Missing, malformed or stale timestamp; missing or malformed signature; wrong signature; secret expired after rotation | `401` `unauthorized` (identical body and headers for all) | nothing in the audit log; metric only |
| Exact replay of an already-claimed request (same timestamp and signature) | `401` `unauthorized` (identical; a caller retries by signing again with a new timestamp) | nothing new; the original Execution is untouched |
| Per-webhook rate limit exceeded (counted for verified requests) | `429` `rate_limited` with `Retry-After` | nothing created; metric only |
| Body is not valid JSON, not an object, too deep or too many keys | `400` `invalid_payload` | no claim consumed, no Execution; audit `webhook.delivery_rejected` |
| Same `Idempotency-Key` seen again with the same body within 24 h | `202` with the ORIGINAL `execution_id` and header `Idempotency-Replayed: true` | no new Execution, no new quota use |
| Same `Idempotency-Key` with a different body | `409` `idempotency_conflict` | no new Execution |
| Monthly executions or token budget exhausted (ADR-017) | `402` `quota_exceeded` with `{resource, limit, used, plan}` | no row, no dispatch; audit `webhook.delivery_rejected` |
| Concurrent executions at the plan limit (ADR-017) | `429` `quota_exceeded` (distinguished from `rate_limited` by `code`) | no row, no dispatch; audit `webhook.delivery_rejected` |
| Creating a webhook over the Organization limit | `402` `quota_exceeded`, `resource: webhooks` | nothing created |
| Webhook management by a role without `webhooks:manage` | `403` | nothing |
| Management request for another Organization's webhook | `404` | nothing |
| Execution row committed but Temporal unreachable | `503` `dispatch_failed` | the Execution row exists as `FAILED` with error type `DispatchFailed` (as for `launch`); the replay claim is consumed, so the caller retries with a new signature, or an `Idempotency-Key` returns this failed Execution |
| Webhook secret cannot be decrypted (missing cipher key) | `401` `unauthorized` to the caller | error logged without secret material; alert metric |
| Database unavailable | `503` | nothing |

`429` and `402` for quotas never reveal anything the caller could not learn after authenticating, because they are only reached after a valid signature.

## Security considerations

- **No oracle.** One generic `401` for every authentication failure, with the same body, headers and (as far as practical) timing. Missing headers, bad timestamp, wrong MAC, expired secret and replay are indistinguishable. This deliberately differs from the billing webhook, which answers `400` with distinct messages and checks the MAC before the timestamp. `404` for unknown, disabled and deleted webhooks is likewise identical.
- **Constant time.** `hmac.compare_digest` on equal-length byte strings, both secrets compared during an overlap, dummy HMAC on malformed input.
- **Replay and idempotency are different things.** The replay claim (unique insert on the signature) means a captured request is processed at most once and is useless after 5 minutes. The idempotency key lets a caller safely retry with a fresh signature. The claim, the idempotency row, the quota decision and the Execution row are one transaction, so a crash or a race cannot process one request twice (exactly one concurrent insert wins; the loser sees a unique violation and answers as above).
- **Never log secrets or signatures.** Neither the secret, the signature header, the timestamp-plus-signature replay key, nor the raw body appears in application logs, error messages, audit entries, traces or metrics labels. Only the SHA-256 forms stored in `webhook_deliveries` exist. The access-log format for `/hooks/` omits request headers and the body. `public_id` is a locator, not a secret, but is also not logged at INFO.
- **Secret handling.** Shown once; stored only as ADR-013 ciphertext with its key id; decrypted in memory per request; never returned by any read endpoint; the cipher key lives in the environment (`AGENTFLOW_ENCRYPTION_KEYS`) and not in the database.
- **Untrusted payload.** The body is Untrusted Content (ADR-031). It is size-capped, parsed as data only, never evaluated, never interpolated into prompts as instructions, and a Workflow author must treat it like email or web text. The signature proves who sent it, not that its content is safe.
- **Resource protection.** Size cap enforced while streaming; rate limit per webhook; Organization webhook limit; the ADR-017 quotas apply, so a leaked secret can at worst consume the plan allowance (which is the reason for fast rotation with no overlap and for disable).
- **Pre-authentication abuse.** The per-webhook rate limit counts verified requests, so an attacker who knows only the URL cannot lock out the real caller. Unauthenticated floods are bounded by the size cap, the cheap `404`/`413` checks, and a coarse per-source limit in front (see Proposed details).
- **Isolation.** Every row carries `organization_id`; a webhook can start only its own Workflow in its own Organization; the Execution is created with the webhook's Organization scope and no user identity.
- **Transport.** The public URL must be served over TLS in production (ADR-018); the signature does not protect confidentiality.

## Testing locally (Docker only, no external service)

Run the stack with `make up`. Create a webhook as an Admin or Owner through the API; the response contains `url` and `secret` once. Then sign and send with this helper (the ADR proposes it as `scripts/send-webhook.sh`; it needs only `openssl` and `curl`, which are present on the host or in the API container):

```bash
#!/usr/bin/env bash
# usage: send-webhook.sh <url> <secret> '<json body>' [idempotency-key]
set -euo pipefail
URL="$1"; SECRET="$2"; BODY="$3"; KEY="${4:-}"
TS=$(date +%s)
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')
curl -sS -i -X POST "$URL" \
  -H 'Content-Type: application/json' \
  -H "X-AgentFlow-Timestamp: $TS" \
  -H "X-AgentFlow-Signature: v1=$SIG" \
  ${KEY:+-H "Idempotency-Key: $KEY"} \
  --data-binary "$BODY"
```

```bash
./scripts/send-webhook.sh http://localhost:8000/hooks/<public_id> '<secret>' '{"order_id":"A-1001"}'
# 202 {"execution_id":"...","status":"PENDING"}
```

To see the failures, send a wrong secret (`401`), an old timestamp by editing `TS` (`401`), the same request twice with a captured `TS` and signature (second is `401`), a body over 256 KiB (`413`), and 61 requests within a minute (`429`). Follow the Execution with `GET /organizations/{org}/executions/{id}`. Note that `--data-binary` is used so curl sends exactly the bytes that were signed.

## Acceptance tests

- [x] Create: Admin and Owner can create; the secret is returned once and never again (`GET` has no secret); Editor and Viewer get `403` on create, rotate, disable, delete and `200` on view.
- [x] The secret is at least 32 random bytes; the database column holds ADR-013 ciphertext only (no plaintext, checked by the existing plaintext-column test pattern) and a key id.
- [x] A correctly signed JSON request returns `202` with an `execution_id`; the Execution has `trigger_type = webhook`, the `webhook_id`, no creator user, and the `trigger.webhook` Node output `payload` equals the body.
- [x] The documented worked example vector verifies; a tampered body, a wrong secret, a missing or malformed header, and a wrong `v1` prefix all return the same `401` (identical body and headers).
- [x] Timestamp 301 s old and 301 s in the future are refused; 299 s is accepted.
- [x] Constant-time comparison: the code path uses `hmac.compare_digest`, and both secrets are always compared during an overlap (unit test with a spy).
- [x] Atomic claim: an exact replay is refused with `401`; 8 concurrent identical requests produce exactly one Execution and seven `401`s (real parallel connections, as in the ADR-017 race tests; fails without the unique constraint).
- [x] Idempotency: the same key and body within 24 h returns the original `execution_id` and creates no second Execution; the same key and a different body is `409`; a key on another webhook is independent; after 24 h the key is reusable.
- [x] Rotation: the new secret works immediately; the old secret works until `previous_valid_until` (24 h default) and then returns `401`; `overlap_seconds = 0` revokes the old one at once; a second rotation drops the oldest secret.
- [x] Disabled, deleted, unknown and archived-Workflow webhooks return the identical `404`; re-enabling restores service.
- [x] A body of 262,144 bytes is accepted and 262,145 bytes is `413` without reading the rest; non-JSON content type is `415`; invalid JSON, a non-object, depth 33 or over 10,000 keys is `400` with no Execution.
- [x] The 61st verified request in a minute is `429` with `Retry-After`; requests with bad signatures do not consume the budget of the real caller.
- [x] Quotas: at the monthly limit the response is `402`; at the concurrency limit `429 quota_exceeded`; no row and no dispatch in both cases; the Organization webhook limit (26th webhook) is `402`.
- [x] Dispatch failure: the Execution is recorded `FAILED` with `DispatchFailed` and the response is `503`.
- [ ] Observability and audit: accepted deliveries produce `execution.started` with `webhook_id` and `trace_id` and the ADR-016 events; management actions produce the audit entries listed; no audit entry for unauthenticated failures.
  _Partly met: the audit entries (`execution.started` with `webhook_id` and `trace_id`, the management entries, no entry for unauthenticated failures) and the trace id handed to the workflow are tested. The ADR-016 events themselves are written by the worker's existing path and were not asserted for a webhook-started run._
- [x] Log hygiene: after a run of valid and invalid deliveries, a scan of application logs, audit rows and error bodies finds no secret, no signature header value and no payload content.
- [x] Organization isolation: another Organization's webhook management calls are `404`; a webhook cannot start another Organization's Workflow.
- [ ] The local curl and helper script recipe works end to end against the Docker stack.
  _Partly met: the helper script and `make webhook-send` were run against a real uvicorn process of this branch, the Docker Postgres and the Docker dev Temporal (202, `Idempotency-Replayed`, 401 for a wrong secret and a stale timestamp). The shared Compose `api` container was not rebuilt, so the recipe was not run against that container._

## Related ADRs

- ADR-003: append-only `audit_logs`, `organization_id` conventions.
- ADR-004: roles (Owner, Admin, Editor, Viewer) and default-deny permissions.
- ADR-005 and ADR-019: Workflow schema, the new `trigger.webhook` Node, References to its `payload`.
- ADR-011: the execution path and Temporal dispatch.
- ADR-013: the credential cipher used to encrypt the secret.
- ADR-015: the other automatic Trigger (schedules); `webhook_id` mirrors `schedule_id`.
- ADR-016: trace ids, events and logs for webhook-started Executions.
- ADR-017: quotas (`402`/`429`) and the signed billing webhook this design stays consistent with.
- ADR-018: TLS and production exposure of the public endpoint.
- ADR-031: Untrusted Content handling of the payload.

## Proposed details (not yet reviewed)

These were not settled in the design interview and need review:

- The endpoint path `/hooks/{public_id}`, the `afwh_` secret prefix, and the `X-AgentFlow-*` header names beyond the examples in the brief.
- `public_id` length (24 random bytes) and the request body shape of the `202` response.
- Rotation overlap default of 24 hours, the `overlap_seconds` range (0 to 7 days), and the "rotate with no overlap" option.
- Replay-claim retention of 10 minutes, and answering an exact replay with the generic `401` rather than the original result.
- Webhook limit of 25 per Organization, flat across plans (plan tiers could differ later), and counting disabled webhooks.
- Rate-limit configurability between 1 and 600 per minute, a fixed one-minute window, counting verified requests only, and a coarse per-source limit in front of the endpoint for unauthenticated floods (value not chosen).
- Idempotency key format (128 characters, `A-Za-z0-9._:-`), `409` for a key reused with a different body, and the `Idempotency-Replayed` header.
- Payload rules: top-level object only, depth at most 32, at most 10,000 keys, duplicate keys rejected; `415` for non-JSON content types.
- `webhook.delivery_rejected` audit entries for authenticated refusals, and no audit entries for unauthenticated failures.
- Binding to the latest Workflow Version by default with an optional pinned version, and the `404` for a webhook whose Workflow is archived.
- The `webhooks:read` and `webhooks:manage` permission names, and the management route shapes.
- The `trigger.webhook` Node having only the `payload` output (no headers, received time or delivery id).
- The helper script location `scripts/send-webhook.sh`.
- A `503 dispatch_failed` status after a committed `FAILED` row.

## Implementation notes

The design follows the ADR and the owner's approval of every item under "Proposed details". Code map: [webhooks](../architecture/webhooks.md).

- **Schema.** `trigger.webhook` (`WebhookTriggerNode`, empty `WebhookTriggerConfig`), port contract (no input, output `payload` of type `object`), validator config registration, fixture `all-node-types.json`, editor palette entry. JSON Schema and TypeScript types regenerated with `make schema`. The generator's allow-list was deliberately not extended: the generator cannot propose webhook triggers.
- **Data.** Migration `0012` (down revision `0011`): `webhooks`, `webhook_deliveries`, `workflow_executions.webhook_id` with a composite FK, and the `trigger_type` CHECK now includes `webhook`. Both tables carry `organization_id` with composite FKs. The secret is ADR-013 ciphertext plus key id. The atomic claim is the unique `(webhook_id, replay_key)` insert; the idempotency key has its own unique `(webhook_id, idempotency_key_hash)`.
- **Delivery.** `POST /hooks/{public_id}` in the order of the ADR. `ExecutionService.launch` gained `webhook_id` and a `before_commit` hook so the claim, quota admission, the Execution row and the audit entry are one transaction. A webhook has no user: the scope uses a nil-UUID user that `launch` never writes (creator empty, audit actor `system`).
- **Worker.** `trigger.webhook` outputs `{"payload": <body>, "content_trust": "untrusted"}` (the `content_trust` label follows `email.search`; ADR-031 may refine it). The Execution `input` is the raw verified body.
- **Judgement calls.** (1) The per-webhook limiter is the existing in-process sliding-window `RateLimiter` (ADR-018), not a fixed window; it has the same single-process limitation. (2) A replayed signature is refused by a read-only check before the rate limiter, so a captured request cannot drain the real caller's budget. (3) A coarse per-source limit in front of the endpoint is the existing limiter with a new bucket `rate_limit_hooks` (600 per window), on in production only. (4) An invalid `Idempotency-Key` is `400 invalid_idempotency_key` (the ADR gives no status). (5) NaN, Infinity and NUL characters in a payload are `400` (JSONB cannot store them). (6) `AGENTFLOW_PUBLIC_BASE_URL` builds the shown URL. (7) `rate_limit_per_minute` is a column on `webhooks` (not in the conceptual table). (8) The request log writes `/hooks/{public_id}` instead of the real path. (9) Caddy routes `/hooks/*` to the API.
- **Shared files touched.** `models/{enums,executions,__init__}.py`, `services/{executions,authorization}.py`, `schemas/executions.py`, `core/{config,request_logging}.py`, `main.py`, worker `registry.py`, schema `models.py` and `ports.py`, validator `rules.py`, editor `catalog.ts`, generated schema and types, `Makefile`, `Caddyfile`, `docker-compose.prod.yml`, `apps/api/tests/db/{conftest,test_authorization_matrix,test_security_attacks}.py`, docs.

## Test results

Final run on this branch (Postgres on localhost:5433 shared with other agents, dev Temporal): plain `uv run pytest apps/api -q` with a copied .env: 603 passed. Full `uv run pytest`: 1365 passed, 1 xfailed (pre-existing), 3 failed and 38 errors on the first run; the 38 errors were `too many clients` from the shared Postgres, one worker scheduling test timed out under load (it passes alone: 13 passed), the plaintext-column test needed the ciphertext prefix `previous_encrypted_` added to its allow-list (fixed), and the JSON Schema was stale after a docstring edit (`make schema` re-run, schema drift tests pass: 105 Python, 17 TypeScript); on the re-run of the scheduling and persistence directories plus the platform constraints test, 123 passed and 1 scheduling test timed out under load (it passes alone). ruff check and format clean, mypy strict clean (281 + 73 source files), lint-imports 11 kept 0 broken, pnpm lint, typecheck, check:cycles clean, pnpm test 17 + 170 passed. Webhook tests added: 46 (signing unit tests, API test modules test_webhook_*.py, one worker test) covering the acceptance checklist; all 46 pass. Local recipe run against a real uvicorn process, Docker Postgres and Docker Temporal.

Process note: the ADR's acceptance checklist was the agreed set of test seams. Each slice started from a failing test (schema port contract, worker handler, management API, delivery, size and payload rules, rate limit, quotas, dispatch failure, idempotency, log hygiene). The authentication code was written together with the delivery endpoint (it cannot safely exist without it), so the authentication, rotation and disable/delete tests were green on first run; they verify existing behaviour, not new code.

## Known limitations

- **Wave 1 integration.** Migration `0012` now follows `0011` (the chain is 0010, 0011, 0012, 0013) and keeps `playground` in the `trigger_type` check. The `trigger.webhook` output carries ADR-031's label as `content_source: "webhook"`.

- The rate limiter is in-process: with several API replicas the effective limit is multiplied, and a restart resets it (ADR-018).
- A webhook has one signature scheme version (`v1`); a retry after a failed dispatch needs a new signature (or an Idempotency-Key, which returns the failed Execution).
- Expired `webhook_deliveries` rows are purged lazily, when the same webhook next receives a delivery; there is no background purge, so rows of an idle webhook stay until its next delivery.
- The worker side proves the `payload` output with the time-skipping test environment, not with the full API-to-worker path in one test.
- The ADR-031 labelling beyond the `content_trust` key (prompt delimiting, UI plain-text rendering) belongs to ADR-031.
- No UI to create webhooks or show their URL yet: management is API-only. The editor palette only offers the node.
- The chain is linear (0010, 0011, 0012, 0013); the trigger-type CHECK keeps `playground` (ADR-020); its downgrade fails while webhook-started executions exist (deliberately).
- A real deployment behind a proxy must set `AGENTFLOW_PUBLIC_BASE_URL` for the shown URL to be correct.

## Completion record

- Commit hash: see `git log -- docs/adr/ADR-028-webhook-triggers.md` (branch `adr/028-webhooks`)
- Result: Implemented (pending approval). 16 of 18 acceptance criteria met; 2 partly met (see above).
