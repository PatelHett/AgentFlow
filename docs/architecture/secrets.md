# Secrets management (ADR-018)

No real credentials exist in this project and none are ever committed. Development uses the placeholder values in `.env.example`; production reads **files**.

## Where each secret lives

| Secret                                                             | Production source                                             | Read by                             |
| ------------------------------------------------------------------ | ------------------------------------------------------------- | ----------------------------------- |
| Postgres password                                                  | Docker secret `postgres_password` -> `POSTGRES_PASSWORD_FILE` | postgres, temporal, temporal-schema |
| Database URL (contains the password)                               | Docker secret `agentflow_database_url`                        | api, worker, migrate                |
| Access-token signing key                                           | Docker secret `agentflow_auth_signing_key`                    | api, migrate                        |
| Local users (`email:scrypt-hash`)                                  | Docker secret `agentflow_local_users`                         | api, migrate                        |
| Billing webhook secret                                             | Docker secret `agentflow_billing_webhook_secret`              | api                                 |
| Credential encryption keys (Fernet, newest first)                  | Docker secret `agentflow_encryption_keys`                     | api, worker                         |
| OpenAI key, Google OAuth client secret (optional, none exist here) | environment of that service only (`.env.prod`, never in git)  | worker / api                        |

Secret files are created by `infrastructure/ops/gen_secrets.py` (standard library, `secrets` module): random values, the directory `0700`, files readable by the container user (the bind-mounted file keeps its host mode; the directory keeps other host users out). The web tier receives no secrets. Docker mounts them at `/run/secrets/<name>`; `AGENTFLOW_SECRETS_DIR=/run/secrets` makes pydantic-settings read each one as the setting of the same (lower-case) name. Precedence is `init > environment > .env > secret files`: an environment variable overrides a file, which the tests use to prove the refusals below without touching real files.

## Startup refuses unsafe configuration

With `AGENTFLOW_ENVIRONMENT=production` the API and the worker validate their settings before serving and exit with `unsafe production configuration: <VARIABLE> <reason>` (never the value; pydantic's `hide_input_in_errors` is on) when:

- the signing key is empty, shorter than 32 characters, a known development value, a placeholder fragment (`changeme`, `dev_only`, `example`...), made of too few distinct characters or only digits;
- the database URL has no password, a well-known one (`postgres`, `password`, `agentflow`, `agentflow_dev_only`...), a placeholder, or fewer than 16 characters;
- `AGENTFLOW_AUTH_PROVIDER=dev` (any email logs in), or `local` with no users;
- the webhook secret, when set, is weak;
- the CORS allow-list contains `*`.

The same checks run for the one-shot `migrate` job (it loads the same settings). Tests: `apps/api/tests/hardening/test_production_settings.py`, `apps/worker/tests/test_production_config.py`, and the live refusals in `infrastructure/tests/test_prod_stack.py`.

## Logs never contain secrets

Log lines are JSON; messages and exception text are masked for bearer tokens, JWTs, URL credentials and `key=value` secrets, and the process registers its own secret values (signing key, DB password, webhook secret, encryption keys) so an exact occurrence is masked wherever it appears. uvicorn's access log (query strings carry stream tokens and OAuth state) is off; the application's own access line has no query and no headers. See [observability](observability.md).

## Rotation

Procedures assume the production stack is running. After each rotation run `make prod-db-backup && make prod-db-restore-check` only if the database credentials changed.

| Secret                 | Procedure                                                                                                                                                                                                                                                                                                       | Effect                                                                  |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| Signing key            | `python infrastructure/ops/gen_secrets.py --rotate signing-key`, then `make up-prod` (recreates `api`)                                                                                                                                                                                                          | every session and access token is invalid; everyone logs in again       |
| Webhook secret         | `--rotate webhook-secret`; set the same value at the billing provider (the mock provider signs with it); `make up-prod`                                                                                                                                                                                         | old signatures are rejected immediately                                 |
| Encryption keys        | `--rotate encryption-key` prepends a new `k<n+1>` key and keeps the old ones, `make up-prod`. Stored connection credentials stay readable (old keys decrypt) and are re-encrypted with the new first key when next written. Remove an old key from the file only after every connection was re-saved.           | no downtime, no data loss                                               |
| Administrator password | `--rotate admin-password` (new random password in `secrets/admin_password.txt`), `make up-prod`; or add/replace an `email:hash` line in `agentflow_local_users` (`python -m app.services.passwords`)                                                                                                            | that user's existing sessions end at their next refresh                 |
| Postgres password      | 1. `ALTER ROLE agentflow PASSWORD '<new>'` via `docker compose ... exec postgres psql`; 2. write the new value to `secrets/postgres_password` and the new URL to `secrets/agentflow_database_url` (URL-encode special characters); 3. `make up-prod` (recreates postgres' dependents). Do 1 and 2 back to back. | brief API/worker errors until recreated; Temporal reconnects on restart |

Rotate on a schedule (at least yearly, signing key quarterly) and immediately after any suspected exposure ([incident response](../runbooks/incident-response.md)).

## Limits

Docker secrets for Compose are bind-mounted files, so they are exactly as safe as the host directory permissions; there is no secret store, no audit trail of reads and no automatic rotation. The OpenAI key and Google OAuth client secret, if configured, are plain environment variables of their service (the `llm` package reads the environment only).

LLM provider API keys entered in the UI (ADR-023) are stored in `llm_provider_configs` encrypted with the same keys. `make db-reencrypt` and the rotation job only re-encrypt integration connections, so after rotating the encryption key keep the old key in `AGENTFLOW_ENCRYPTION_KEYS` until every provider key has been re-saved (Edit, paste the key again).
