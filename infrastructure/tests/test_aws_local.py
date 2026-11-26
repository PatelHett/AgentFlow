"""Local AWS emulator (Moto): S3, Secrets Manager, SNS, SES, and a real use: database backups.

Uses its own compose project and host port, so it never touches a developer's running stack.
Only dummy credentials are used; no AWS account is involved.
"""

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from helpers import BASE, DEV, ENV_FILE, REPO_ROOT, compose

AWS = REPO_ROOT / "docker-compose.aws.yml"
PROJECT = "agentflow-awstest"
PORT = "24566"
ENDPOINT = f"http://127.0.0.1:{PORT}"
ENV = {"AWS_HOST_PORT": PORT}


def dc(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return compose(*args, files=(AWS,), project=PROJECT, env=ENV, check=check)


def client(service: str):  # type: ignore[no-untyped-def]
    return boto3.client(  # type: ignore[call-overload]
        service,
        endpoint_url=ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",  # dummy: the emulator ignores credentials
        aws_secret_access_key="test",  # noqa: S106
    )


@pytest.fixture(scope="module", autouse=True)
def emulator() -> Iterator[None]:
    dc("up", "-d", "--wait", "--wait-timeout", "120")
    yield
    if os.environ.get("AGENTFLOW_KEEP_STACK") != "1":
        dc("down", "-v", "--remove-orphans", check=False)


def test_emulator_is_healthy_and_bound_to_localhost() -> None:
    ps = json.loads(dc("ps", "--format", "json").stdout.strip().splitlines()[0])
    assert ps["Health"] == "healthy"
    published = [p for p in ps["Publishers"] if p["PublishedPort"]]
    assert published and all(p["URL"] == "127.0.0.1" for p in published)


def test_s3_object_round_trip() -> None:
    s3 = client("s3")
    s3.create_bucket(Bucket="roundtrip")
    s3.put_object(Bucket="roundtrip", Key="hello.txt", Body=b"agentflow")

    body = s3.get_object(Bucket="roundtrip", Key="hello.txt")["Body"].read()

    assert body == b"agentflow"


def test_secrets_manager_stores_and_returns_a_secret() -> None:
    sm = client("secretsmanager")
    sm.create_secret(Name="agentflow/test", SecretString="not-a-real-secret")

    value = sm.get_secret_value(SecretId="agentflow/test")["SecretString"]

    assert value == "not-a-real-secret"


def test_sns_topic_accepts_a_published_message() -> None:
    sns = client("sns")
    arn = sns.create_topic(Name="agentflow-alerts")["TopicArn"]

    response = sns.publish(TopicArn=arn, Message="execution failed", Subject="alert")

    assert response["MessageId"]


def test_ses_sends_an_email_from_a_verified_address() -> None:
    ses = client("ses")
    ses.verify_email_identity(EmailAddress="noreply@agentflow.dev")

    response = ses.send_email(
        Source="noreply@agentflow.dev",
        Destination={"ToAddresses": ["het@example.com"]},
        Message={"Subject": {"Data": "Summary"}, "Body": {"Text": {"Data": "hello"}}},
    )

    assert response["MessageId"]


def test_init_script_creates_the_standard_resources() -> None:
    script = REPO_ROOT / "infrastructure" / "aws" / "init.py"
    env = {
        **os.environ,
        "AWS_ENDPOINT_URL": ENDPOINT,
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
    }  # noqa: S106
    for _ in range(2):  # must be idempotent
        subprocess.run(
            ["uv", "run", "python", str(script)],
            check=True,
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )

    assert "agentflow-backups" in [b["Name"] for b in client("s3").list_buckets()["Buckets"]]


@pytest.fixture
def dev_postgres() -> Iterator[dict[str, str]]:
    """A throwaway dev Postgres of its own (own project and port), so the test needs no `make up`
    stack and never touches a developer's. Returns the environment that selects it."""
    project = "agentflow-awstest-db"
    files = (BASE, DEV)
    env = {"POSTGRES_HOST_PORT": "24433"}
    compose("up", "-d", "--wait", "postgres", files=files, project=project, env=env)
    try:
        yield {
            "AGENTFLOW_COMPOSE_FILES": f"{BASE}:{DEV}",
            "AGENTFLOW_COMPOSE_PROJECT": project,
            "AGENTFLOW_COMPOSE_ENV_FILE": str(ENV_FILE),
            **env,
        }
    finally:
        compose(
            "down", "-v", "--remove-orphans", files=files, project=project, env=env, check=False
        )


def test_database_backup_is_uploaded_to_local_s3(
    tmp_path: Path, dev_postgres: dict[str, str]
) -> None:
    script = REPO_ROOT / "infrastructure" / "aws" / "backup_db.py"
    env = {
        **os.environ,
        **dev_postgres,
        "AWS_ENDPOINT_URL": ENDPOINT,
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
    }  # noqa: S106
    result = subprocess.run(
        ["uv", "run", "python", str(script)],
        check=False,
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

    keys = [o for o in client("s3").list_objects_v2(Bucket="agentflow-backups")["Contents"]]
    assert keys and keys[0]["Size"] > 0 and keys[0]["Key"].endswith(".dump")


@pytest.mark.parametrize("script_name", ["init.py", "backup_db.py"])
def test_scripts_refuse_to_touch_real_aws_without_an_explicit_opt_in(
    script_name: str, tmp_path: Path
) -> None:
    # No AWS_ENDPOINT_URL: boto3 would silently use real AWS (and any credentials in ~/.aws).
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),  # fake home: no credentials, and no network call is possible
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    script = REPO_ROOT / "infrastructure" / "aws" / script_name

    result = subprocess.run(
        ["uv", "run", "python", str(script)],
        check=False,
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "AWS_ENDPOINT_URL" in result.stderr
    assert "AGENTFLOW_ALLOW_REAL_AWS" in result.stderr


def test_scripts_run_against_real_aws_only_with_the_opt_in_flag(tmp_path: Path) -> None:
    # With the flag the guard passes; with no credentials the run then fails inside boto3 instead.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "AGENTFLOW_ALLOW_REAL_AWS": "1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_DEFAULT_REGION": "us-east-1",
    }
    script = REPO_ROOT / "infrastructure" / "aws" / "init.py"

    result = subprocess.run(
        ["uv", "run", "python", str(script)],
        check=False,
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )

    assert "AGENTFLOW_ALLOW_REAL_AWS" not in result.stderr  # not blocked by the guard
    assert result.returncode != 0 and "redentials" in result.stderr  # failed later: no creds
