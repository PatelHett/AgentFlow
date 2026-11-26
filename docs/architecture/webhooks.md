# Webhook triggers (ADR-028)

An outside system starts a Workflow by sending a signed JSON request to an unguessable URL. The request goes through the same quota, audit and observability path as every other Execution. Decision and rationale: [ADR-028](../adr/ADR-028-webhook-triggers.md). Execution path: [execution](execution.md). Quotas: [billing](billing.md). Controls in front of the endpoint: [security](security.md).

## Pieces

| Piece               | Where                                                                                                                                                                                                    |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Node type           | `trigger.webhook` (`workflow_schema.models.WebhookTriggerNode`): no inputs, one output port `payload` (object)                                                                                           |
| Tables              | `webhooks`, `webhook_deliveries`, `workflow_executions.webhook_id` (migration `0012`)                                                                                                                    |
| Signing and payload | `app/services/webhook_signing.py` (pure functions)                                                                                                                                                       |
| Management          | `app/services/webhooks.py`, `app/api/webhooks.py` (`/organizations/{org}/webhooks`)                                                                                                                      |
| Delivery            | `app/services/webhook_delivery.py`, `POST /hooks/{public_id}` in `app/api/webhooks.py`                                                                                                                   |
| Start               | `ExecutionService.launch(webhook_id=..., before_commit=...)`: trigger type `webhook`, no creator, system audit actor                                                                                     |
| Worker              | `trigger.webhook` handler: output `{"payload": <body>, "content_trust": "untrusted", "content_source": "webhook"}`; an Agent that receives it gets it in an ADR-031 `<untrusted source="webhook">` block |
| Local helper        | `scripts/send-webhook.sh`, `make webhook-send`                                                                                                                                                           |

## Request processing

1. Per-source limit (`AGENTFLOW_RATE_LIMIT_HOOKS`, production only), then resolve `public_id`: unknown, deleted, disabled, or archived Workflow is the same `404`.
2. `Content-Type` must be `application/json` (`charset=utf-8` allowed), else `415`. The body is read with a streaming cap of 262,144 bytes (`413`; an oversized body is cut off, never read to the end).
3. Authenticate (`verify_signature`): timestamp within 300 s either way, signature `v1=` plus 64 lowercase hex, HMAC over `timestamp.body` for the current secret and the unexpired previous one. Every check is evaluated before the one outcome is chosen; both secrets are always compared with `hmac.compare_digest`; missing or malformed input runs a dummy HMAC. Any failure, including an already-used signature, is the identical `401 {"detail":"unauthorized","code":"unauthorized"}`. Nothing is written.
4. Per-webhook rate limit (default 60 per minute, 1 to 600), counted only for verified requests, `429` with `Retry-After`.
5. Parse the body: UTF-8 JSON, top-level object, no duplicate keys, depth at most 32, at most 10,000 keys, no NaN or NUL. Else `400 invalid_payload` and an audit entry `webhook.delivery_rejected`; no claim is consumed.
6. One transaction: purge this webhook's expired delivery rows, insert the claim (`webhook_deliveries`, unique on `(webhook_id, replay_key)` and on `(webhook_id, idempotency_key_hash)`, `ON CONFLICT DO NOTHING`), quota admission, the Execution row, the `execution.started` audit entry, link the claim to the Execution, commit. A quota refusal rolls everything back (no claim, no row) and is audited as `webhook.delivery_rejected` in a new transaction.
7. Dispatch to Temporal after the commit. `202 {"execution_id", "status": "PENDING"}`. A dispatch failure leaves a `FAILED` row (`DispatchFailed`), consumes the claim and answers `503 dispatch_failed`.

Replay versus idempotency: the replay claim (SHA-256 of timestamp and signature, kept 10 minutes) makes a captured request usable once. An `Idempotency-Key` (1 to 128 characters of `A-Za-z0-9._:-`, SHA-256 stored, kept 24 hours, scoped to the webhook) lets a caller retry with a fresh signature: same body returns the original `execution_id` with `Idempotency-Replayed: true`, a different body is `409 idempotency_conflict`. A row that carries a key lives 24 hours (its claim with it).

A replayed signature is refused by a read-only check before the rate limiter, so replaying a captured request cannot use up the real caller's budget; the unique insert still decides races between identical concurrent requests.

## How a caller signs a request

Sign the ASCII timestamp (whole Unix seconds), a single `.`, and the exact body bytes you send. Send the timestamp in `X-AgentFlow-Timestamp` and `v1=<lowercase hex HMAC-SHA256>` in `X-AgentFlow-Signature`. The HMAC key is the secret string exactly as shown (`afwh_...`) as UTF-8. Sign the bytes you transmit, not a re-serialized copy.

Worked example (a documentation secret, not a real one; the digest is asserted in `apps/api/tests/test_webhook_signing.py` and was computed independently with openssl):

```text
secret    = afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG
timestamp = 1764100000
body      = {"order_id":"A-1001","total":42}
signed    = 1764100000.{"order_id":"A-1001","total":42}
signature = v1=53ae7cc4f6faf9ce22eedab5c23f69680fa379e797a24c87069c8c37a48f5fbf
```

```bash
SECRET='afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG'
TS=1764100000
BODY='{"order_id":"A-1001","total":42}'
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')
curl -sS -i -X POST "https://<host>/hooks/<public_id>" \
  -H 'Content-Type: application/json' \
  -H "X-AgentFlow-Timestamp: $TS" -H "X-AgentFlow-Signature: v1=$SIG" \
  --data-binary "$BODY"          # --data-binary: curl must send exactly the signed bytes
```

Python:

```python
import hashlib, hmac, json, time, urllib.request

body = json.dumps({"order_id": "A-1001"}, separators=(",", ":")).encode()
ts = str(int(time.time()))
sig = "v1=" + hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
req = urllib.request.Request(url, data=body, method="POST", headers={
    "Content-Type": "application/json", "X-AgentFlow-Timestamp": ts, "X-AgentFlow-Signature": sig})
```

## Managing webhooks

`POST /organizations/{org}/webhooks` with `{"workflow_id", "name", "workflow_version_id"?, "rate_limit_per_minute"?}` returns `201` with `url` and `secret`; the secret is never returned again (list and view show state, `previous_valid_until` and `last_delivery_at`). The target Workflow Version (pinned, else the latest) must contain exactly one `trigger.webhook` node. `POST .../{id}/rotate` with optional `{"overlap_seconds": 0..604800}` (default 86,400; `0` revokes the old secret at once); rotating again drops the older previous secret immediately. `disable`, `enable`, and `DELETE` (soft delete). Permissions: `webhooks:read` (every role), `webhooks:manage` (Admin and Owner). Limit: 25 live webhooks per Organization (disabled count), the 26th is `402 quota_exceeded` with `resource: webhooks`.

The returned `url` is built from `AGENTFLOW_PUBLIC_BASE_URL` (default `http://localhost:8000`; `https://localhost:8443` in the production Compose file, where Caddy routes `/hooks/*` to the API).

Secrets exist only as ADR-013 ciphertext plus the key id; the cipher key lives in `AGENTFLOW_ENCRYPTION_KEYS`. A webhook whose secret cannot be decrypted answers the generic `401` and logs a message without any secret material.

## Local testing (Docker only, no external service)

Create a webhook with the management API, then:

```bash
WEBHOOK_URL=http://localhost:8000/hooks/<public_id> WEBHOOK_SECRET='afwh_...' \
  make webhook-send BODY='{"order_id":"A-1001"}'            # 202 {"execution_id": ..., "status": "PENDING"}
./scripts/send-webhook.sh <url> <secret> '{"a":1}' my-key   # explicit arguments and an Idempotency-Key
WEBHOOK_TIMESTAMP=$(( $(date +%s) - 1000 )) ./scripts/send-webhook.sh <url> <secret> '{"a":1}'   # 401: stale
WEBHOOK_CONTENT_TYPE=text/plain ./scripts/send-webhook.sh <url> <secret> '{"a":1}'                # 415
```

Follow the Execution with `GET /organizations/{org}/executions/{id}` (`trigger_type` is `webhook`, `webhook_id` is set, `created_by_id` is empty).

## Tests

`apps/api/tests/test_webhook_signing.py` (the scheme, the worked example, tolerance, the `compare_digest` spy); `apps/api/tests/db/test_webhook_*.py` (management and roles, authentication, replay, limits and quotas, idempotency, rotation, disable and delete, concurrency with real parallel connections, audit, log hygiene, isolation); `apps/worker/tests/test_webhook_trigger.py` (the `payload` output).
