# Incident response

For the production Compose stack on one machine. Severity guide: **S1** data exposure, credential compromise or full outage; **S2** a feature or tenant is broken, no exposure; **S3** degraded or noisy.

## 1. Detect and triage (first 15 minutes)

```bash
export C="docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml"
$C ps -a                                   # states and health of every container, one-shot jobs
curl -sk https://localhost:8443/health      # through the proxy
$C logs --since 15m api worker proxy        # JSON lines: filter by trace_id, level, status
```

Every API response carries `X-Trace-Id`; the same id is on the API access line, on the execution (`trace_id`) and on the worker's `node started/completed/failed` lines. Ask the reporter for it (or take it from the failing execution) and `grep` the logs for it.

| Symptom                                                                  | Likely cause and first action                                                                                                                                       |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| a service restarts in a loop, log says `unsafe production configuration` | a secret or setting is missing, weak or a development default. Fix the named variable (the value is never logged), `make up-prod`.                                  |
| `api`/`worker` never start, `migrate` failed                             | read `$C logs migrate`. Do not force the app up. See [deploy-and-rollback](deploy-and-rollback.md) (bad migration).                                                 |
| executions stay `RUNNING`/`PENDING`                                      | `$C ps worker`: not healthy means no poller. Restart it: `$C restart worker` (SIGKILL is safe: Temporal resumes executions, steps are idempotent).                  |
| many `429` in the access log                                             | a client is hitting a rate limit; find the address in the proxy log, decide whether it is abuse (block it at the host firewall) or raise the limit in the settings. |
| `401` bursts on `/auth/login`                                            | password guessing. The per-account and per-address limits already throttle it; rotate the affected user's password.                                                 |
| disk full / out of memory                                                | `docker system df`; container limits in `docker-compose.prod.yml` kill the offender, not the host.                                                                  |

## 2. Contain

- **Suspected credential compromise** (any secret in `./secrets`, a leaked token): rotate it now with [secrets.md](../architecture/secrets.md#rotation). Rotating `agentflow_auth_signing_key` invalidates every session at once.
- **A tenant's account is abused**: remove the user from `agentflow_local_users` and restart `api` (sessions of removed users die on the next refresh; rotate the signing key to cut them immediately).
- **Active attack on the HTTP surface**: `$C stop proxy` takes the whole site off the network while keeping the data tier running.
- **Preserve evidence** before restarting or recreating containers: `$C logs --no-color > incident-$(date +%s).log`.

## 3. Eradicate and recover

Fix the cause, redeploy with [deploy-and-rollback](deploy-and-rollback.md), restore data only if it was damaged ([backup-restore](backup-restore.md)). Confirm with `make ci`'s security scan (`make security`) that no known-vulnerable dependency or committed secret remains.

## 4. After the incident

Write the report within 5 working days: timeline (UTC, from the logs), impact (which tenants, which data, the data-loss window if a restore happened), root cause, what detected it, what was changed (link the commit), and the follow-up actions with owners. If personal data may have been exposed, the controller's legal notification duties apply: involve the project owner immediately.

## Runbooks for specific situations

- Lost or corrupted data: [backup-restore.md](backup-restore.md)
- Bad release or migration: [deploy-and-rollback.md](deploy-and-rollback.md)
- Secret rotation: [secrets.md](../architecture/secrets.md)
- Vulnerability found by a scanner: [vulnerability-triage.md](vulnerability-triage.md)
- Worker died mid-execution: nothing to do; verify with `$C ps worker`; Temporal replays the workflow and activities are idempotent (ADR-011).
