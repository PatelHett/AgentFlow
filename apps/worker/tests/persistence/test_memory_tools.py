"""ADR-026 acceptance tests at the Tool seam: the real memory Tools through the real ToolRunner and
the Postgres store on the real migrated schema."""

import pytest
from memory_support import AGENT_VERSION, MemoryWorld
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import Engine

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(engine: Engine) -> MemoryWorld:  # noqa: F811
    return MemoryWorld(engine)


@pytest.mark.parametrize("scope", ["session", "persistent"])
async def test_write_then_read_returns_the_value_and_its_provenance(
    world: MemoryWorld, scope: str
) -> None:
    execution = world.execution()
    entry = {"scope": scope, "namespace": "prefs", "key": "tone"}

    written = await world.call(
        "memory.write",
        {**entry, "value": "short summaries"},
        execution=execution,
        node="writer",
        labels=("mailbox",),
    )
    read = await world.call("memory.read", entry, execution=execution)

    assert written == {"written": True, "replaced": False}
    assert read["found"] is True
    assert read["value"] == "short summaries"
    assert read["provenance"] == {
        "execution_id": str(execution),
        "step_id": "writer",
        "agent_version_id": AGENT_VERSION,
        "source_labels": ["agent_generated", "mailbox"],
        "written_by": "agent",
        "written_at": read["provenance"]["written_at"],
    }
