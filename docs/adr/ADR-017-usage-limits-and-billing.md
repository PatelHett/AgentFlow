# ADR-017: Usage limits and billing

- **Status:** Implemented (pending approval)
- **Phase:** 6 – Product Completion
- **Priority:** Medium
- **Depends on:** ADR-016
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Meter usage per organization and enforce quotas server-side, behind a billing-provider abstraction.

## Context

SaaS requires plans, limits and cost control for LLM usage.

## Alternatives considered

- Client-side limits: rejected.

## Consequences

- + Cost control.
- - Webhook idempotency needed.

## Scope (requirements)

- Free and paid plans; track executions, tokens, integrations, concurrency.
- Quotas; billing abstraction; usage dashboards.
- Server-side enforcement; idempotent billing webhooks.

## Acceptance tests

- [x] Quota enforcement; usage aggregation; concurrency accounting.
- [x] Webhook signature validation; duplicate webhooks; plan changes; organization isolation.

## Implementation notes

Full description: [docs/architecture/billing.md](../architecture/billing.md).

- Migration `0007` (down_revision `0006`): `organization_subscriptions` (one row per organization, plan key CHECK, provider ids; created lazily, backfilled as free for existing organizations) and `billing_webhook_events` (unique `(provider, event_id)`, append-only triggers). ADR-003 conventions: `organization_id` FK on both tables, constraints for invariants.
- Plans (`free`, `pro`) are defined in code (`app/services/plans.py`) with four limits: executions per UTC month, AI tokens per month (ADR-016 step usage), connected integrations, concurrent executions.
- Enforcement is server-side only. Executions: `ExecutionService.start` (API dispatch path) checks monthly runs, the token budget and concurrency before the row is created. Integrations: `start_connect` and again at the OAuth callback when a new (or previously revoked) account would take a slot. Over-limit answers are typed: HTTP 402 `quota_exceeded` (executions, tokens, integrations) or 429 (concurrent executions, which clear when a run finishes), body `{detail, code, resource, limit, used, plan}`.
- Token budget decision: checked at run start in the API, not before each agent step in the worker. A run that starts under budget can overshoot it (documented limitation); no worker change was needed.
- Race safety: each decision locks the organization's subscription row (`SELECT ... FOR UPDATE`, created with `ON CONFLICT DO NOTHING` first) and holds the lock until the run row is committed.
- Usage is derived from existing tables (no counters that can drift). Endpoints: `GET /organizations/{org}/usage`, `/usage/daily` (every member), `/billing` (admin and owner), `POST /billing/checkout`, `POST /billing/cancel` (owner). Cross-organization access is 404.
- `BillingProvider` port with `MockBillingProvider` (no network). Webhook `POST /billing/webhooks/{provider}`: HMAC-SHA256 over `<t>.<raw body>`, constant-time compare, 300 s tolerance, secret `AGENTFLOW_BILLING_WEBHOOK_SECRET` (empty placeholder in `.env.example`; empty means 503). Event id inserted in the same transaction as the plan change, so duplicates and replays are no-ops. Plan changes happen only via webhooks.
- Downgrade policy: effective immediately; nothing is deleted; in-flight runs finish; new runs/connections are blocked while any usage is at or over a limit (`over_limit` flag in the usage response).
- Existing tests edited: `test_authorization_matrix.py` (webhook route is public, signature-authenticated), `tests/db/conftest.py` and `db_support.py` (webhook secret in test settings, billing fixtures import).

## Test results

Actual runs from the worktree (Postgres :5433):

- Full `uv run pytest`: 581 passed (before the post-review fixes; see the final report of `fix/observability-billing` for the current numbers).
- Billing tests (`apps/api/tests/db/test_billing_*.py`) plus `test_migrations.py`: 44 passed. Seam 1 quotas/metering: 8 API tests plus 2 race tests with real parallel connections; seam 2 webhooks: 9 plus a concurrent duplicate-delivery race; seam 3 plans: 7; seam 4 API/isolation: 10; migrations: 7.
- The concurrent-run race test was first run with the row lock disabled and failed (`assert 8 == 2`: all eight starts admitted), then passed with the lock.
- Migration drift test and up/down/up round trip: pass.
- `ruff check`, `ruff format --check`: clean. Both `make typecheck` mypy runs: no issues. `lint-imports`: 10 contracts kept. `pnpm lint/typecheck/test`: pass (70 tests). madge: no cycles.
- `make test-infra` not run: no Docker files changed.

Process note: tests were written one slice at a time and shown red first (quotas, then API/dashboard, webhooks, plans); slice tests for tokens/concurrency/integrations were added together in one red run.

## Known limitations

- Token usage is metered from every step that recorded usage, failed and retried attempts included (see ADR-016 for what a failed attempt cannot report), and checked at run start: an in-flight run can overshoot the budget and one run can use many tokens. Stored counters that are not plain numbers count as 0 (a malformed row no longer fails `/usage` and run starts).
- Billing period is the UTC calendar month for every organization, not the provider's billing cycle.
- Webhook events are applied in event-time order per organization: the payload must carry `created` (unix seconds) and an older event than the last applied one is recorded with outcome `stale` and ignored. Events with an equal time are applied in arrival order, and an event dated more than 5 minutes in the future is rejected. Ordering uses the provider's clock, so a provider whose event times are not monotonic per subscription would need a sequence number instead. The mock provider's payload gained the required `created` field.
- A webhook body is capped at 64 KB before it is read (`Content-Length` first, then while streaming): HTTP 413. Signature failures (missing, malformed, wrong MAC, stale) all give the same error to the caller; the reason is only logged. Per-IP rate limiting of the endpoint is ADR-018.
- Only the mock provider exists; real checkout, cancellation calls and payment-failure handling are not implemented (`subscription.updated` and `subscription.canceled` are the only applied event types).
- A refused manual run leaves no record (no audit entry for quota refusals); a refused scheduled fire is recorded as a `CANCELLED` row (`QuotaExceeded`) in the schedule's history and does not count against usage. Revoked connections keep their row but do not count.
- Scheduled fires are admitted by the worker with the same plan table and SQL as the API (`agentflow_execution.quota`), under the same subscription-row lock. Refused fires are not retried or queued; the plan's concurrent-run limit can refuse part of a burst of recovered `catch_up` runs. The monthly period uses the worker's clock when the fire is recorded.
- The admission SQL lives in the shared execution-contract package (which now depends on SQLAlchemy); integration limits remain API-only.
- Plans and limits change only by deploying code; there are no per-organization overrides.

## Completion record

- Commit hash: _see final report_
- Result: READY
