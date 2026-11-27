"""ADR-033 against the real migrated Postgres: a connection resolves only for its owner, who must
be the execution's acting user (manual run: who started it; schedule or webhook: its creator)."""

import datetime as dt
import uuid

import pytest
from fake_google import FakeGoogle
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from sqlalchemy import text
from tool_world import NOW, World

from agentflow_integrations import ErrorCode, MockMailConnector
from agentflow_tools import ConnectionUnavailableError
from worker.postgres_store import PostgresExecutionStore
from worker.tool_adapters import PostgresConnectionResolver

pytestmark = pytest.mark.anyio


@pytest.fixture
def world(engine) -> World:  # type: ignore[no-untyped-def]  # noqa: F811
    return World(engine)


def resolver(world: World, mail: MockMailConnector | None = None) -> PostgresConnectionResolver:
    return PostgresConnectionResolver(
        world.engine, world.cipher, {"mock": mail or MockMailConnector()}, clock=lambda: NOW
    )


def new_user(world: World, *orgs: uuid.UUID) -> uuid.UUID:
    with world.engine.begin() as conn:
        user = uuid.UUID(
            str(
                conn.execute(
                    text("insert into users (email, display_name) values (:e, 'P') returning id"),
                    {"e": f"p-{uuid.uuid4().hex}@example.com"},
                ).scalar_one()
            )
        )
        for org in orgs:
            conn.execute(
                text(
                    "insert into organization_members (organization_id, user_id, role) "
                    "values (:o, :u, 'editor')"
                ),
                {"o": org, "u": user},
            )
    return user


def owned_connection(world: World, owner: uuid.UUID) -> uuid.UUID:
    """A mock-provider connection of `world.org_a` whose owner is `owner`."""
    connection = world.connection(world.org_a)
    with world.engine.begin() as conn:
        conn.execute(
            text("update integration_connections set connected_by_id = :u where id = :c"),
            {"u": owner, "c": connection},
        )
    return connection


def execution(
    world: World,
    *,
    created_by: uuid.UUID | None = None,
    schedule_creator: uuid.UUID | None = None,
    webhook_creator: uuid.UUID | None = None,
    org: uuid.UUID | None = None,
) -> uuid.UUID:
    """An execution row in `org`, started manually, by a schedule or by a webhook."""
    org = org or world.org_a
    tag = uuid.uuid4().hex[:10]
    with world.engine.begin() as conn:

        def one(sql: str, **params: object) -> uuid.UUID:
            return uuid.UUID(str(conn.execute(text(sql), params).scalar_one()))

        project = one(
            "insert into projects (organization_id, name) values (:o, :n) returning id",
            o=org,
            n=tag,
        )
        workflow = one(
            "insert into workflows (organization_id, project_id, name) "
            "values (:o, :p, :n) returning id",
            o=org,
            p=project,
            n=tag,
        )
        version = one(
            "insert into workflow_versions (organization_id, workflow_id, version_number, "
            'definition) values (:o, :w, 1, \'{"nodes": [], "edges": []}\'::jsonb) returning id',
            o=org,
            w=workflow,
        )
        schedule = webhook = None
        if schedule_creator is not None:
            schedule = one(
                "insert into workflow_schedules (organization_id, workflow_id, name, cron, "
                "timezone, temporal_schedule_id, created_by_id) "
                "values (:o, :w, 's', '0 9 * * *', 'UTC', :t, :u) returning id",
                o=org,
                w=workflow,
                t=f"sch-{tag}",
                u=schedule_creator,
            )
        if webhook_creator is not None:
            webhook = one(
                "insert into webhooks (organization_id, workflow_id, name, public_id, "
                "encrypted_secret, encryption_key_id, created_by_id) "
                "values (:o, :w, :p, :p, decode('00', 'hex'), 'k', :u) returning id",
                o=org,
                w=workflow,
                p=tag,
                u=webhook_creator,
            )
        trigger = "schedule" if schedule else "webhook" if webhook else "manual"
        return one(
            "insert into workflow_executions (organization_id, workflow_id, "
            "workflow_version_id, trigger_type, temporal_workflow_id, created_by_id, "
            "schedule_id, webhook_id) values (:o, :w, :v, :tt, :t, :c, :s, :h) returning id",
            o=org,
            w=workflow,
            v=version,
            tt=trigger,
            t=f"wf-{tag}",
            c=created_by,
            s=schedule,
            h=webhook,
        )


async def test_a_manual_run_uses_the_connection_of_the_person_who_started_it(
    world: World,
) -> None:
    owner = new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    resolved = await resolver(world).resolve(
        world.org_a, str(connection), "mail", execution_id=execution(world, created_by=owner)
    )

    assert resolved.connection_id == str(connection)


async def test_another_person_cannot_use_it_even_in_the_same_organization(
    world: World,
) -> None:
    owner, other = new_user(world, world.org_a), new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a, str(connection), "mail", execution_id=execution(world, created_by=other)
        )


@pytest.mark.parametrize("role", ["admin", "owner"])
async def test_an_admin_or_owner_cannot_use_someone_elses_connection(
    world: World, role: str
) -> None:
    owner, boss = new_user(world, world.org_a), new_user(world, world.org_a)
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "update organization_members set role = :r "
                "where organization_id = :o and user_id = :u"
            ),
            {"r": role, "o": world.org_a, "u": boss},
        )
    connection = owned_connection(world, owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a, str(connection), "mail", execution_id=execution(world, created_by=boss)
        )


async def test_a_scheduled_run_acts_as_the_schedules_creator(world: World) -> None:
    owner, other = new_user(world, world.org_a), new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    ok = await resolver(world).resolve(
        world.org_a, str(connection), "mail", execution_id=execution(world, schedule_creator=owner)
    )
    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a,
            str(connection),
            "mail",
            execution_id=execution(world, schedule_creator=other),
        )

    assert ok.connection_id == str(connection)


async def test_a_webhook_run_acts_as_the_webhooks_creator(world: World) -> None:
    owner, other = new_user(world, world.org_a), new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    ok = await resolver(world).resolve(
        world.org_a, str(connection), "mail", execution_id=execution(world, webhook_creator=owner)
    )
    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a,
            str(connection),
            "mail",
            execution_id=execution(world, webhook_creator=other),
        )

    assert ok.connection_id == str(connection)


async def test_a_run_with_no_known_acting_user_fails_closed(world: World) -> None:
    owner = new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a, str(connection), "mail", execution_id=execution(world)
        )
    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(world.org_a, str(connection), "mail")
    with pytest.raises(ConnectionUnavailableError):  # an unknown execution
        await resolver(world).resolve(
            world.org_a, str(connection), "mail", execution_id=uuid.uuid4()
        )


async def test_the_callers_claim_is_ignored_when_an_execution_names_the_acting_user(
    world: World,
) -> None:
    owner, other = new_user(world, world.org_a), new_user(world, world.org_a)
    connection = owned_connection(world, owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a,
            str(connection),
            "mail",
            execution_id=execution(world, created_by=other),
            acting_user_id=owner,  # a claim must not override the execution's own record
        )


async def test_a_person_who_left_the_organization_no_longer_runs_their_mailbox(
    world: World,
) -> None:
    owner = new_user(world, world.org_a)
    connection = owned_connection(world, owner)
    run = execution(world, schedule_creator=owner)
    with world.engine.begin() as conn:
        conn.execute(
            text("delete from organization_members where organization_id = :o and user_id = :u"),
            {"o": world.org_a, "u": owner},
        )

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(world.org_a, str(connection), "mail", execution_id=run)


async def test_another_organizations_execution_cannot_reach_it(world: World) -> None:
    owner = new_user(world, world.org_a, world.org_b)
    connection = owned_connection(world, owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_b,
            str(connection),
            "mail",
            execution_id=execution(world, created_by=owner, org=world.org_b),
        )


@pytest.mark.parametrize("status", ["revoked", "expired"])
async def test_a_revoked_or_expired_connection_does_not_resolve_for_its_owner(
    world: World, status: str
) -> None:
    owner = new_user(world, world.org_a)
    connection = owned_connection(world, owner)
    with world.engine.begin() as conn:
        conn.execute(
            text("update integration_connections set status = :s where id = :c"),
            {"s": status, "c": connection},
        )

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world).resolve(
            world.org_a, str(connection), "mail", execution_id=execution(world, created_by=owner)
        )


async def test_a_rejected_refresh_marks_the_owners_connection_expired(world: World) -> None:
    owner = new_user(world, world.org_a)
    connection = world.connection(world.org_a, expires=NOW - dt.timedelta(hours=1))
    with world.engine.begin() as conn:
        conn.execute(
            text("update integration_connections set connected_by_id = :u where id = :c"),
            {"u": owner, "c": connection},
        )
    mail = MockMailConnector()
    mail.fail_with(ErrorCode.AUTH_EXPIRED)
    run = execution(world, created_by=owner)

    with pytest.raises(ConnectionUnavailableError):
        await resolver(world, mail).resolve(world.org_a, str(connection), "mail", execution_id=run)

    with world.engine.connect() as conn:
        status = conn.execute(
            text("select status from integration_connections where id = :c"), {"c": connection}
        ).scalar_one()
    assert status == "expired"


async def test_revalidation_at_run_time_lists_only_the_acting_users_connections(
    world: World, store: PostgresExecutionStore
) -> None:
    """The worker re-validates the version before running: someone else's connection must be
    reported as unavailable (check_tool_nodes), exactly like the API's validate endpoint."""
    owner, other = new_user(world, world.org_a), new_user(world, world.org_a)
    mine, theirs = owned_connection(world, owner), owned_connection(world, other)
    run = execution(world, created_by=owner)
    with world.engine.connect() as conn:
        ids = conn.execute(
            text("select workflow_id, workflow_version_id from workflow_executions where id = :e"),
            {"e": run},
        ).one()

    loaded = store.load_version(world.org_a, ids[0], ids[1], run)
    nobody = store.load_version(world.org_a, ids[0], ids[1], None)

    assert loaded is not None and nobody is not None
    assert [c.id for c in loaded.connections] == [str(mine)]
    assert str(theirs) not in [c.id for c in loaded.connections]
    assert nobody.connections == ()


async def test_tokens_are_refreshed_with_the_organizations_own_google_app(world: World) -> None:
    """No environment credentials: the worker reads the organization's saved Google app (its
    secret decrypted in memory) to refresh the owner's expired token."""
    owner = new_user(world, world.org_a)
    sealed = world.cipher.encrypt_text("org-client-secret")
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "insert into organization_google_apps (organization_id, client_id, "
                "encrypted_client_secret, encryption_key_id, public_base_url, updated_by_id) "
                "values (:o, 'org-client-id', :s, :k, 'https://flow.acme.com', :u)"
            ),
            {"o": world.org_a, "s": sealed.ciphertext, "k": sealed.key_id, "u": owner},
        )
    connection = world.connection(
        world.org_a, provider="gmail", expires=NOW - dt.timedelta(hours=1)
    )
    with world.engine.begin() as conn:
        conn.execute(
            text("update integration_connections set connected_by_id = :u where id = :c"),
            {"u": owner, "c": connection},
        )
    google = FakeGoogle()
    google.add_message("m1")
    resolver = PostgresConnectionResolver(
        world.engine, world.cipher, {}, clock=lambda: NOW, http=google.client()
    )

    resolved = await resolver.resolve(
        world.org_a, str(connection), "mail", execution_id=execution(world, created_by=owner)
    )

    refresh = [r for r in google.requests if r.form.get("grant_type") == "refresh_token"]
    assert resolved.provider == "gmail"
    assert [r.form["client_id"] for r in refresh] == ["org-client-id"]
    assert [r.form["client_secret"] for r in refresh] == ["org-client-secret"]
