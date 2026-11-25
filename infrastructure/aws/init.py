"""Create the standard local AWS resources (idempotent). Safe to run repeatedly.

Reads AWS_ENDPOINT_URL, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY and AWS_DEFAULT_REGION from the
environment (see .env.example). Pointing it at real AWS would create the same resources there.
"""

import os

import boto3
from botocore.exceptions import ClientError

BACKUP_BUCKET = "agentflow-backups"
ALERT_TOPIC = "agentflow-alerts"
SENDER = "noreply@agentflow.dev"
SIGNING_KEY_SECRET = "agentflow/auth-signing-key"  # noqa: S105 - the secret's name, not a value


def require_explicit_target() -> None:
    """Refuse to run unless the target is the local emulator or real AWS was explicitly chosen.

    Without AWS_ENDPOINT_URL, boto3 silently talks to REAL AWS using any credentials it finds
    (environment, ~/.aws profiles, SSO). These scripts must never do that by accident.
    """
    if os.environ.get("AWS_ENDPOINT_URL") or os.environ.get("AGENTFLOW_ALLOW_REAL_AWS") == "1":
        return
    raise SystemExit(
        "Refusing to run: AWS_ENDPOINT_URL is not set, so this would use REAL AWS and whatever "
        "credentials are on this machine.\n"
        "Use the local emulator (`make aws-up`; AWS_ENDPOINT_URL=http://localhost:4566 in .env), "
        "or set AGENTFLOW_ALLOW_REAL_AWS=1 if you really mean real AWS."
    )


def ensure_bucket(name: str) -> None:
    try:
        boto3.client("s3").create_bucket(Bucket=name)
    except ClientError as error:
        if error.response["Error"]["Code"] not in {
            "BucketAlreadyOwnedByYou",
            "BucketAlreadyExists",
        }:
            raise


def ensure_secret(name: str, value: str) -> None:
    secrets = boto3.client("secretsmanager")
    try:
        secrets.create_secret(Name=name, SecretString=value)
    except ClientError as error:
        if error.response["Error"]["Code"] != "ResourceExistsException":
            raise
        secrets.put_secret_value(SecretId=name, SecretString=value)


def main() -> None:
    require_explicit_target()
    ensure_bucket(BACKUP_BUCKET)
    boto3.client("sns").create_topic(Name=ALERT_TOPIC)  # create_topic is idempotent
    boto3.client("ses").verify_email_identity(EmailAddress=SENDER)
    signing_key = os.environ.get("AGENTFLOW_AUTH_SIGNING_KEY")
    if signing_key:
        ensure_secret(SIGNING_KEY_SECRET, signing_key)
    print(f"Local AWS ready: bucket {BACKUP_BUCKET}, topic {ALERT_TOPIC}, sender {SENDER}")


if __name__ == "__main__":
    main()
