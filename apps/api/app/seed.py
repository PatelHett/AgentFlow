"""Idempotent seed data for local development only (never run against production)."""

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import load_settings
from app.core.database import make_engine, make_session_factory
from app.models import Organization, User
from app.models.enums import Role
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import (
    AgentDefinitionRepository,
    OrgScope,
    ProjectRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)

DEMO_ORG_SLUG = "demo"
DEMO_USERS: dict[str, Role] = {
    "owner@agentflow.dev": Role.OWNER,
    "admin@agentflow.dev": Role.ADMIN,
    "editor@agentflow.dev": Role.EDITOR,
    "viewer@agentflow.dev": Role.VIEWER,
}


def _node(
    node_id: str,
    node_type: str,
    category: str,
    config: dict[str, object],
    inputs: list[dict[str, object]],
    outputs: list[dict[str, object]],
    position: tuple[int, int],
) -> dict[str, object]:
    return {
        "id": node_id,
        "type": node_type,
        "category": category,
        "config": config,
        "inputs": inputs,
        "outputs": outputs,
        "metadata": {
            "label": node_id,
            "description": None,
            "position": {"x": position[0], "y": position[1]},
        },
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


# A graph in the current ADR-005 schema: a manual trigger feeds an LLM summarizer.
DEMO_WORKFLOW: dict[str, object] = {
    "schema_version": "1.0",
    "nodes": [
        _node(
            "start",
            "trigger.manual",
            "trigger",
            {},
            [],
            [{"name": "payload", "type": "object", "required": True}],
            (0, 0),
        ),
        _node(
            "summarize",
            "agent.llm",
            "agent",
            {"prompt": "Summarize the email", "model": None, "connection_id": None},
            [{"name": "payload", "type": "object", "required": True}],
            [{"name": "summary", "type": "string", "required": True}],
            (250, 0),
        ),
    ],
    "edges": [{"id": "e1", "source": "start", "target": "summarize", "source_handle": None}],
}


def seed_development_data(session: Session) -> None:
    identity = IdentityRepository(session)

    users: dict[str, User] = {}
    for email, role in DEMO_USERS.items():
        users[email] = identity.get_user_by_email(email) or identity.create_user(
            email=email, display_name=role.value.title()
        )

    org = session.scalars(
        select(Organization).where(Organization.slug == DEMO_ORG_SLUG)
    ).one_or_none()
    if org is None:
        org = identity.create_organization(
            name="Demo Organization", slug=DEMO_ORG_SLUG, owner_id=users["owner@agentflow.dev"].id
        )
        for email, role in DEMO_USERS.items():
            if role is not Role.OWNER:
                identity.add_member(org.id, users[email].id, role)
        _seed_content(session, identity.open_scope(users["owner@agentflow.dev"].id, org.id))


def _seed_content(session: Session, scope: OrgScope) -> None:
    project = ProjectRepository(session, scope).add(name="Support Automation")
    workflow = WorkflowRepository(session, scope).add(
        project_id=project.id, name="Email Assistant", created_by_id=scope.user_id
    )
    WorkflowVersionRepository(session, scope).create_next(workflow.id, DEMO_WORKFLOW)
    AgentDefinitionRepository(session, scope).add(
        name="Email Summarizer",
        config={"model": "gpt-4.1-mini", "system_prompt": "You summarize emails concisely."},
        created_by_id=scope.user_id,
    )


def main() -> None:
    try:
        settings = load_settings()
    except ValidationError as error:  # e.g. a production environment that fails its startup checks
        raise SystemExit(
            "Refusing to seed: AGENTFLOW_ENVIRONMENT must be 'development' "
            f"({error.error_count()} invalid setting(s))."
        ) from None
    if settings.environment != "development":
        raise SystemExit(
            f"Refusing to seed: AGENTFLOW_ENVIRONMENT must be 'development', "
            f"not '{settings.environment}'."
        )
    if not settings.database_url:
        raise SystemExit("Set AGENTFLOW_DATABASE_URL (see .env.example).")
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        seed_development_data(session)
    print("Seeded development data (organization slug: demo).")


if __name__ == "__main__":
    main()
