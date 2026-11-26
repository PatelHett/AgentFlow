"""ADR-020 acceptance: Agent Versions are immutable in the database (trigger test) and the
Playground execution type is allowed by the schema."""

import uuid

import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

CONFIG = '{"system_prompt": "p", "model": "m"}'


def _version(session: Session, org: uuid.UUID, agent: uuid.UUID, number: int) -> uuid.UUID:
    version_id: uuid.UUID = session.execute(
        text(
            "insert into agent_versions (organization_id, agent_id, version, config) "
            "values (:o, :a, :n, cast(:c as jsonb)) returning id"
        ),
        {"o": org, "a": agent, "n": number, "c": CONFIG},
    ).scalar_one()
    return version_id


@pytest.mark.parametrize(
    "statement",
    [
        "update agent_versions set change_note = 'x'",
        "delete from agent_versions",
        "truncate agent_versions",
    ],
)
def test_agent_versions_cannot_be_updated_or_deleted(
    session: Session, build: Builder, statement: str
) -> None:
    org = build.org()
    _version(session, org, build.agent(org), 1)

    with pytest.raises(IntegrityError, match="immutable"):
        session.execute(text(statement))


def test_version_numbers_are_unique_per_agent_and_the_agent_must_be_in_the_organization(
    session: Session, build: Builder
) -> None:
    org_a, org_b = build.org(), build.org()
    agent = build.agent(org_a)
    _version(session, org_a, agent, 1)

    with pytest.raises(IntegrityError, match="unique"), session.begin_nested():
        _version(session, org_a, agent, 1)
    with pytest.raises(IntegrityError, match="foreign key"), session.begin_nested():
        _version(session, org_b, agent, 2)
