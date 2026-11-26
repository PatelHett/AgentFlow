# Human approval system (ADR-014)

An **Approval** is a person's decision on a request that an **Execution** made. While it waits the
Execution is `WAITING_APPROVAL` and the Temporal workflow is parked durably; a person decides
through the API and the workflow resumes. Nothing past the gate runs without it.

## Two ways an Execution asks

| Kind        | Raised by                                                                                                                        | Bound to                                                            |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `gate`      | an `approval.human` node (config: `prompt`)                                                                                      | the node only; data passes through once approved                    |
| `tool_call` | an `action.tool` node whose call is a sensitive side effect (`ToolSpec.requires_approval` / predicate, e.g. `http.request` POST) | the Execution, the Tool and a SHA-256 digest of the exact arguments |

A handler never waits itself. It raises `ApprovalNeededError`; `execute_node` leaves the step
`WAITING_APPROVAL` and returns `NodeOutcome.approval`; the workflow then runs, in order:

1. `request_approval` activity: inserts the `approval_requests` row (`expires_at = now + ttl`),
   moves the Execution to `WAITING_APPROVAL`, writes an `execution.status` event and the audit entry
   `approval.requested`, all in one transaction. Idempotent per `(execution, node)` while pending.
2. `workflow.wait_condition` on the approval signal, bounded by the remaining time and re-checked
   every 5 minutes.
3. `settle_approval` activity after every wake-up. **The database decides**: the signal is only a
   wake-up. If the request is still pending the workflow keeps waiting (a lost or premature signal
   cannot approve anything). When the deadline passes it is told to expire the request.
4. Approved: the node is run again with the approved request id (the Execution is back to
   `RUNNING`). Rejected or expired: the Execution fails.

## Outcomes (documented states)

| Event                                                  | Request status                          | Execution                               | Step                            |
| ------------------------------------------------------ | --------------------------------------- | --------------------------------------- | ------------------------------- |
| approved                                               | `approved`                              | continues, `RUNNING`                    | `COMPLETED` after the node runs |
| rejected                                               | `rejected`                              | `FAILED`, error type `ApprovalRejected` | `FAILED`                        |
| nobody decides in time                                 | `expired`                               | `FAILED`, error type `ApprovalExpired`  | `FAILED`                        |
| Execution cancelled / timed out / failed while waiting | `expired` (`decision_comment` says why) | `CANCELLED` / `FAILED`                  | `CANCELLED` / `FAILED`          |

A rejection is `FAILED`, not `CANCELLED`: the guarded operation did not happen and the cause is
recorded (`ApprovalRejected`), while `CANCELLED` stays "a person stopped the run". No new status was
added to the CHECK constraints (ADR-003 states: pending, approved, rejected, expired).

TTL: `AGENTFLOW_APPROVAL_TTL_SECONDS` on the worker (default 24 h). The Execution's overall
timeout still applies while waiting.

## Data (migration `0008`)

`approval_requests` (ADR-003) gains `requested_by_id` (who started the Execution), `tool_name` +
`arguments_digest` (both or neither), `consumed_at` (an approved grant was used) and the index
`ix_approval_requests_org_status_created`. Decided rows are immutable: the trigger
`trg_approval_requests_guard` rejects any UPDATE of a decided row except setting `consumed_at` once
on an approved one, rejects DELETE of decided rows, and stops a pending row's question
(`requested_action`, `context`, `expires_at`, binding, ...) from being rewritten; only the decision
columns may change. The pending-to-decided transition is checked by the existing
`valid_decision` constraint (approver and time required, expiry has no approver).

## API (`/organizations/{org}/approvals`)

| Endpoint             | Role                                   | Notes                                                                                                             |
| -------------------- | -------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `GET /`              | Editor, Admin, Owner (`approval:read`) | `status` = pending (default), approved, rejected, expired, all; cursor pagination; pending excludes past-due ones |
| `GET /{id}`          | same                                   | requested action, context, expiry, requester, decision                                                            |
| `POST /{id}/approve` | Admin, Owner (`approval:decide`)       | body `{comment?}` (max 1000 chars)                                                                                |
| `POST /{id}/reject`  | Admin, Owner                           | same                                                                                                              |

Authorization (ADR-004): viewers cannot read approvals; editors can read but not decide; only
admins and owners decide. Another organization's id is `404` on every endpoint (non-members get
`404` for the organization itself). **Separation of duties**: the person who started the Execution
may not decide it (`403`) unless no other admin or owner exists, so a one-person organization is not
locked out.

Deciding runs in one transaction under `SELECT ... FOR UPDATE`: the first decision wins; any other
decision, same or opposite, is `409` with `code: approval_already_decided`; a decision at or after
`expires_at` is `409` with `code: approval_expired` and changes nothing. After the commit the
workflow is signalled (`approval.decided`, signal id `approval-<id>-<status>`). A failed signal is
logged and swallowed: the decision is durable and the workflow re-reads it within 5 minutes.

Untrusted content: `requested_action.prompt`, `requested_action.arguments`, `context` and
`decision_comment` can contain text from emails, models or users. They are returned only as JSON
values (never put into titles or messages), after redaction (secrets, email bodies), and the response
carries `content_trust: "untrusted"` plus `untrusted_fields` so a client renders them as plain text.

## Tool gateway (ADR-012)

`ToolRunner.needs_approval(request)` tells the `action.tool` handler whether the exact call is
sensitive. `PostgresApprovalVerifier` replaces the reject-everything default: it consumes a grant
with one conditional `UPDATE approval_requests SET consumed_at ...` that requires the request to be
`approved`, not expired (`expires_at > now`), unused, and equal in organization, execution, tool and
arguments digest. The grant token is the request id, so a forged id grants nothing. Single use: a
second call with the same grant fails. The port's `verify` gained the `execution_id` parameter.

## What the approver sees, expiry and exactly-once

- A Sensitive Tool called by a delegate Agent (ADR-025) pauses the root Step like any other; `requested_action.delegation_chain` lists the Agent names from the root to the caller.

- The request stores the tool arguments complete (credentials redacted, bodies kept, nothing
  truncated) with `arguments_digest` and `arguments_size_bytes` in `requested_action`; the grant binds
  that digest. Arguments above 64 KiB are refused before a request exists
  (`ApprovalArgumentsTooLargeError`, the execution fails as `ToolDenied`). The API returns
  `requested_action` without dropping bodies; `context` (upstream data) still drops email bodies.
- Expiry is decided with the database clock (`clock_timestamp()`) by both the worker and the API
  (list, read, decide, `decided_at`), so clock skew cannot give different answers at the boundary.
- The tool runner replays a stored idempotent result before it checks the (single-use) grant, so a
  retry after a crash does not turn a completed approved call into `ToolDenied`.

## Audit and observability (ADR-016)

- `audit_logs`: `approval.requested` and `approval.expired` (actor `system`, written by the worker);
  `approval.approved` / `approval.rejected` (actor `user`, the approver) with execution, node, kind,
  tool and decision time. Comments are not copied into the audit entry.
- `execution_events`: `execution.status` `WAITING_APPROVAL` (pause) and `RUNNING` (resume), step
  `WAITING_APPROVAL`, and `approval.decided` (approver id and decision) so SSE clients see it live.

## Quotas (ADR-017)

A waiting Execution still counts as concurrent: the concurrency limit counts `PENDING`, `RUNNING`
and `WAITING_APPROVAL`. A forgotten approval holds a slot until it is decided, expires or the
Execution is cancelled. Pending requests expire at the TTL, which frees the slot.

## Tests

- `apps/worker/tests/approvals/` (time-skipping Temporal, in-memory store): pause and resume,
  rejection, unrelated signal, tool gating, expiry, cancellation.
- `apps/worker/tests/persistence/test_approval_persistence.py` (real Postgres): rows, events, audit,
  expiry, and the verifier (expired, used, unapproved, mis-bound grants).
- `apps/api/tests/db/test_approval_api.py` and `test_approval_history.py`: roles, organization
  isolation, duplicates, late decision (database clock), requester rule, untrusted content, complete
  arguments, audit, immutability. `test_approval_concurrency.py`: simultaneous decisions on separate
  connections, exactly one wins.

## Memory writes (ADR-026)

Persistent `memory.write` and `memory.delete` are Sensitive (owner decision, ADR-026): they pause the Step like any Sensitive Tool call and the approver sees `scope`, `namespace`, `entry_key` and the value. Session memory writes need no Approval. The approval grant is bound to the digest of the full arguments as for every Tool, so an approved note cannot be swapped for another.
