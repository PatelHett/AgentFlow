from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from db_support import alembic_config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import URL

from app.models import Base

EXPECTED_TABLES = {
    "users",
    "organizations",
    "organization_members",
    "projects",
    "workflows",
    "workflow_versions",
    "workflow_executions",
    "execution_steps",
    "agent_definitions",
    "integration_connections",
    "approval_requests",
    "audit_logs",
    "workflow_schedules",
    "organization_tool_grants",
    "tool_idempotency_records",
    "llm_provider_configs",
    "memory_entries",
    "organization_memory_settings",
}

EXPECTED_INDEXES = {
    "uq_users_email_lower",
    "ix_organization_members_user_id",
    "ix_workflow_executions_org_workflow_created",
    "ix_workflow_executions_organization_id_status",
    "ix_workflow_executions_org_created",
    "ix_workflow_executions_org_trigger_created",
    "ix_approval_requests_org_created",
    "uq_approval_requests_pending_execution_node",
    "ix_approval_requests_pending_expiry",
    "ix_audit_logs_organization_id_created_at",
    "ix_audit_logs_organization_id_resource_type_resource_id",
}


def test_upgrade_on_empty_database_creates_the_schema(migrated_engine: Engine) -> None:
    tables = set(inspect(migrated_engine).get_table_names())

    assert tables >= EXPECTED_TABLES


def test_expected_indexes_are_created(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        indexes = set(conn.execute(text("select indexname from pg_indexes")).scalars())

    assert indexes >= EXPECTED_INDEXES


def test_every_organization_owned_table_has_an_organization_foreign_key(
    migrated_engine: Engine,
) -> None:
    insp = inspect(migrated_engine)
    org_owned = [
        t
        for t in insp.get_table_names()
        if any(c["name"] == "organization_id" for c in insp.get_columns(t))
    ]

    unscoped = [
        t
        for t in org_owned
        if not any(
            fk["referred_table"] == "organizations"
            and fk["constrained_columns"] == ["organization_id"]
            for fk in insp.get_foreign_keys(t)
        )
    ]

    assert len(org_owned) >= 9
    assert unscoped == []


def test_organization_id_is_never_nullable(migrated_engine: Engine) -> None:
    insp = inspect(migrated_engine)

    nullable = [
        t
        for t in insp.get_table_names()
        for c in insp.get_columns(t)
        if c["name"] == "organization_id" and c["nullable"]
    ]

    assert nullable == []


def test_models_and_migration_describe_the_same_schema(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        diff = compare_metadata(
            MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata
        )

    assert diff == []


def tables_in(url: URL) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_upgrade_downgrade_upgrade_round_trip(fresh_database: URL) -> None:
    cfg: Config = alembic_config(fresh_database)

    command.upgrade(cfg, "head")
    assert tables_in(fresh_database) >= EXPECTED_TABLES

    command.downgrade(cfg, "base")
    assert tables_in(fresh_database) == set()

    command.upgrade(cfg, "head")
    assert tables_in(fresh_database) >= EXPECTED_TABLES


def test_downgrade_removes_trigger_functions(fresh_database: URL) -> None:
    cfg = alembic_config(fresh_database)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    engine = create_engine(fresh_database)
    with engine.connect() as conn:
        functions = set(
            conn.execute(
                text(
                    "select proname from pg_proc "
                    "where proname in ('set_updated_at', 'forbid_modification')"
                )
            ).scalars()
        )
    engine.dispose()

    assert functions == set()
