# Usage limits and billing (ADR-017)

Usage is metered per organization and quotas are enforced server-side, behind a billing-provider port. Nothing the client sends influences a limit.

## Plans

Defined in code (`app/services/plans.py`); the plan an organization is on is its `organization_subscriptions` row (created lazily as `free`; migration `0007` backfills existing organizations).

| Limit                  | Free    | Pro       | Measured from                                                                                                                              |
| ---------------------- | ------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Executions per month   | 100     | 10,000    | `workflow_executions.created_at` in the UTC month                                                                                          |
| AI tokens per month    | 100,000 | 5,000,000 | `execution_steps.details` prompt + completion tokens (ADR-016), from agent steps and from tool steps that call a model (`email.summarize`) |
| Connected integrations | 2       | 20        | `integration_connections` whose status is not `revoked`                                                                                    |
| Concurrent executions  | 2       | 20        | executions in `PENDING`, `RUNNING` or `WAITING_APPROVAL`                                                                                   |

Usage is derived from those tables on demand (no counters that could drift). Runs that failed to reach the engine (`DispatchFailed`) do not count against the monthly limit.

## Enforcement

| Where                                                | Checks                                       |
| ---------------------------------------------------- | -------------------------------------------- |
| `ExecutionService.start` (API dispatch path)         | monthly runs, token budget, concurrent runs  |
| Worker `record_scheduled_execution` (scheduled fire) | monthly runs, token budget, concurrent runs  |
| `ConnectionService.start_connect`                    | integrations                                 |
| `OAuthCallbackService.complete` (new/revoked acct)   | integrations (re-checked: the user was away) |

**Token budget placement.** It is checked when a run starts, not before each agent step in the worker. This keeps the worker free of billing state and needs no change to the activity path; the cost is that a run admitted under budget may overshoot it.

**Errors.** `QuotaExceededError` maps to HTTP 402 (executions, tokens, integrations: upgrade or wait for next month) or 429 (`concurrent_executions`: a finishing run frees a slot). Body: `{"detail", "code": "quota_exceeded", "resource", "limit", "used", "plan"}`. A refused request creates no row and dispatches nothing.

**Race safety.** Every decision first locks the organization's subscription row (`SELECT ... FOR UPDATE`; the row is created with `INSERT ... ON CONFLICT DO NOTHING` beforehand). The lock lasts until the caller commits the row it was admitted for, so concurrent attempts are serialized: the second one waits, then counts the first one's row. Tests start 8 runs at once on separate connections and assert exactly the plan's allowance succeeds (and that without the lock they do not).

## Plans, upgrades, downgrades

Plan changes happen only through authenticated provider webhooks (`subscription.updated` with `data.plan`, `subscription.canceled` to free). `POST /billing/checkout` and `POST /billing/cancel` (owner only) just talk to the provider; the plan stays as it is until the webhook arrives.

**Downgrade policy.** A downgrade applies immediately and deletes nothing. Existing data, history and in-flight runs are untouched. While usage is at or above any new limit, new runs and new connections are refused with the normal typed errors; `over_limit: true` in `GET /usage` tells the dashboard usage is above a limit. It clears by itself when the month rolls over (executions, tokens), runs finish (concurrency) or accounts are disconnected (integrations).

## Provider port and mock

`BillingProvider` (`app/services/billing_provider.py`): `create_checkout`, `cancel_subscription`, `parse_webhook`. `MockBillingProvider` makes no network calls. Selected by `AGENTFLOW_BILLING_PROVIDER` (only `mock` today).

## Webhooks

`POST /billing/webhooks/{provider}`, unauthenticated by bearer token and authenticated by signature:

- Header `X-Billing-Signature: t=<unix>,v1=<hex>`; `v1` is HMAC-SHA256 over `"<t>." + raw body` keyed with `AGENTFLOW_BILLING_WEBHOOK_SECRET`. Compared with `hmac.compare_digest`. `|now - t|` must be within `AGENTFLOW_BILLING_WEBHOOK_TOLERANCE_SECONDS` (300): stale and far-future signatures are rejected even if the MAC is right.
- Empty/unset secret: the endpoint answers 503 and accepts nothing. Forged, tampered, unsigned, malformed or oversized (64 KB) requests: 400 `invalid webhook`, nothing recorded.
- Body size: capped at 64 KB _before_ it is read. The endpoint checks `Content-Length` first and counts bytes while streaming (chunked bodies, lying clients), answering 413 without buffering more than the cap.
- Uniform failure: missing, malformed, forged and stale signatures all give the caller the same 400 `invalid webhook`; the reason (`bad_signature`, `stale_signature`, ...) is logged, never the header, MAC or secret.
- Idempotency: `(provider, event_id)` is unique in `billing_webhook_events`; the insert and the plan change share one transaction. Duplicate or replayed deliveries answer 200 `{"status": "duplicate"}` and change nothing, including when two deliveries race. Unknown organizations and unknown event types answer 200 `ignored`; an unknown plan is a 400.
- Event-time ordering: every event carries `created` (unix seconds, the provider's event time; missing or non-numeric is a 400, more than 5 minutes in the future is a 400). `organization_subscriptions.last_event_at` holds the time of the newest applied plan event. An older event (new id, fresh signature, delivered late) is recorded with `billing_webhook_events.outcome = 'stale'`, changes nothing and answers 200 `ignored`, so a delayed "pro" cannot re-upgrade an organization that cancelled. Outcomes are `processed`, `ignored` (unknown type) or `stale`.

## API

| Endpoint                                                | Roles        |
| ------------------------------------------------------- | ------------ |
| `GET /organizations/{org}/usage`, `/usage/daily`        | every member |
| `GET /organizations/{org}/billing`                      | admin, owner |
| `POST /organizations/{org}/billing/checkout`, `/cancel` | owner        |

A non-member gets 404 on all of them (same as a nonexistent organization).

## Limits of this implementation

See the ADR's known limitations: tokens are metered from completed agent steps and checked at run start, the period is the UTC calendar month, webhook ordering relies on the provider's event time (equal times apply in arrival order), and only the mock provider exists. A usage value in `execution_steps.details` that is not a plain number counts as 0 in SQL (`/usage`, `/usage/daily`, quota checks) instead of raising.

## Scheduled and run-now executions (ADR-015)

Every execution counts toward usage, whatever started it. Manual and "run now" starts go through `ExecutionService.launch`, which calls `QuotaService.admit_execution`. Scheduled fires are recorded by the worker, which cannot import the API, so the plan table (`PLANS`, `plan_for`, `month_period`), the usage SQL and the admission decision live in `agentflow_execution.quota` (the execution-contract package, which the import-linter contract already keeps free of `app` and `worker`). The API's `plans.py`, `BillingRepository` and `QuotaService.admit_execution` call that module, and the worker's `record_scheduled_execution` calls `execution_refusal` in the same transaction that inserts the row, so there is one source of truth and the same subscription-row lock: concurrent fires and manual runs cannot overshoot (a test with parallel connections fails without the lock).

A refused fire is not dispatched and not retried: it is recorded as a `CANCELLED` row with error type `QuotaExceeded` (plus `resource`, `limit`, `used`, `plan`) and shows in the schedule's history. Rows that never ran (`DispatchFailed`, `MissedSchedule`, `WorkflowArchived`, `QuotaExceeded`, `DstSkipped`) are not counted. The concurrent-run limit applies to bursts of recovered `catch_up` runs too, so some of them may be refused on a small plan.

## Memory quota (ADR-026)

`Plan.max_memory_entries` (Free 5,000, Pro 100,000 persistent entries per organization) is enforced by the memory store inside the write transaction (a per-organization advisory lock, so concurrent writes cannot exceed it). It is not yet a row in the usage snapshot or the billing API.
