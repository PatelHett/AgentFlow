# Local AWS (no AWS account needed)

AgentFlow's production plan (ADR-018) may use AWS for backups (S3), secrets (Secrets Manager),
notifications (SNS) and email (SES). To build and test against those APIs without an account, the
repo can run **Moto**, an open-source AWS emulator, in Docker.

## Why Moto, not LocalStack

LocalStack's docs say its container needs an **auth token** to start, and its free tier is not clearly
documented. Moto is Apache-2.0, needs no token or account, pins to an exact image version, and covers
the four services we asked for. It is an emulator: behaviour is close to AWS, not identical (no real IAM
enforcement, no real email delivery). Re-evaluate for ADR-018 if we need services Moto lacks.

## Use it

```bash
make aws-up        # starts Moto on http://localhost:4566 and creates the standard resources
make db-up         # (if not running) the Postgres to back up
make aws-db-backup     # pg_dump -> s3://agentflow-backups/postgres/<timestamp>.dump
make aws-db-backups    # list backups
make aws-down      # stop and delete everything in the emulator
```

`make aws-init` (idempotent) creates the bucket `agentflow-backups`, the SNS topic `agentflow-alerts`, a
verified SES sender `noreply@agentflow.dev`, and a Secrets Manager secret `agentflow/auth-signing-key`
copied from your local `.env`.

From Python (boto3 reads the endpoint and dummy credentials from `.env`):

```python
import boto3
boto3.client("s3").list_buckets()
boto3.client("secretsmanager").get_secret_value(SecretId="agentflow/auth-signing-key")
```

## Going to real AWS later

Remove `AWS_ENDPOINT_URL` and use real credentials (or an IAM role). The same code and scripts then talk
to AWS. Nothing in the application depends on Moto.

## Limits and notes

- Bound to `127.0.0.1` only. The credentials are dummies, and the emulator accepts anything.
- Data lives in memory and is lost when the container stops.
- SES here accepts mail from verified addresses but delivers nothing. The Email Assistant only needs
  Gmail **read** access (ADR-013), not SES.
- ADR-018 completed this: `backup_db.py` also uploads a per-table checksum manifest taken in the dump's snapshot and applies retention (`--keep`), and `restore_db.py` restores into a fresh database and verifies row counts and checksums. Select the stack with `AGENTFLOW_COMPOSE_FILES` / `AGENTFLOW_COMPOSE_PROJECT` / `AGENTFLOW_COMPOSE_ENV_FILE`; see [backup-restore](../runbooks/backup-restore.md). The AWS guard is unchanged: no `AWS_ENDPOINT_URL` and no `AGENTFLOW_ALLOW_REAL_AWS=1` means the scripts refuse to run.
- Tests: `infrastructure/tests/test_aws_local.py` (own compose project and port 24566).
