"""ADR-020 against the real migrated Postgres: an Agent Version is loaded by id and organization,
and is unchanged (and still loadable) after its Agent is edited or archived."""

import json
import uuid

import pytest
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text

from worker.agent_versions import PostgresAgentVersionLoader

pytestmark = pytest.mark.anyio

CONFIG = {"name": "a", "system_prompt": "v1 prompt", "model": "m"}


def _org(engine: Engine) -> uuid.UUID:
    tag = uuid.uuid4().hex[:12]
    with engine.begin() as conn:
        return uuid.UUID(
            str(
                conn.execute(
                    text("insert into organizations (name, slug) values (:s, :s) returning id"),
                    {"s": f"o-{tag}"},
                ).scalar_one()
            )
        )


def _agent_with_version(engine: Engine, org: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    with engine.begin() as conn:
        agent = conn.execute(
            text(
                "insert into agent_definitions (organization_id, name, config) "
                "values (:o, 'a', cast(:c as jsonb)) returning id"
            ),
            {"o": org, "c": json.dumps(CONFIG)},
        ).scalar_one()
        version = conn.execute(
            text(
                "insert into agent_versions (organization_id, agent_id, version, config) "
                "values (:o, :a, 1, cast(:c as jsonb)) returning id"
            ),
            {"o": org, "a": agent, "c": json.dumps(CONFIG)},
        ).scalar_one()
    return agent, version


async def test_a_version_is_unchanged_after_its_agent_is_edited_and_archived(
    engine: Engine,
) -> None:
    org = _org(engine)
    agent, version = _agent_with_version(engine, org)
    loader = PostgresAgentVersionLoader(engine)
    before = await loader.load(org, version)

    with engine.begin() as conn:
        conn.execute(
            text(
                "update agent_definitions set config = cast(:c as jsonb), revision = 2, "
                "status = 'archived' where id = :a"
            ),
            {"c": json.dumps({**CONFIG, "system_prompt": "edited"}), "a": agent},
        )
    after = await loader.load(org, version)

    assert before is not None
    assert after == before  # still loadable (archived Agents still run) and unchanged
    assert after is not None
    assert after.config["system_prompt"] == "v1 prompt"
    assert after.version == 1


async def test_another_organizations_version_is_not_found(engine: Engine) -> None:
    org, other = _org(engine), _org(engine)
    _, version = _agent_with_version(engine, org)

    assert await PostgresAgentVersionLoader(engine).load(other, version) is None
