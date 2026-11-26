"""Agent configuration and versioning (ADR-020): one Draft, immutable numbered Agent Versions.

Permissions come from the trusted tool registry and the organization's Grants, never from prompt
text: the system prompt is stored and diffed as plain data and nothing here reads it for meaning.
"""

import difflib
import uuid
from collections.abc import Collection
from typing import Any

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentflow_llm import (
    Capability,
    LLMCapabilityError,
    LLMConfigurationError,
    LLMProviderResolver,
    RequestedProvider,
)
from agentflow_tools import ToolRegistry, check_agent_tool_separation
from agentflow_tools.agent_config import (
    MAX_AGENTS_PER_ORGANIZATION,
    AgentLimits,
    AgentSettings,
    effective_tools,
    sensitive_tools,
)
from app.models import AgentDefinition, AgentVersion
from app.repositories.agents import AgentRepository, AgentVersionRepository
from app.repositories.scoped import AuditLogRepository, OrgScope, ToolGrantRepository
from app.schemas.agents import AgentResponse, AgentVersionResponse
from app.services.agent_errors import (
    AgentInUseError,
    AgentPublishError,
    DraftConflictError,
    PreconditionRequiredError,
)
from app.services.authorization import Permission, require
from app.services.errors import ConflictError, NotFoundError, UnprocessableError

VERSION_PAGE = 50


def _row_config(row: AgentDefinition) -> dict[str, Any]:
    """The Draft as stored; the columns are authoritative for name and description."""
    return {**row.config, "name": row.name, "description": row.description or ""}


def _strict(row: AgentDefinition) -> AgentSettings:
    try:
        return AgentSettings.model_validate(_row_config(row))
    except ValidationError:
        # a pre-ADR-020 row whose config was never a valid Draft
        raise UnprocessableError(
            "the Agent's configuration is not valid; edit and save it"
        ) from None


def _for_display(row: AgentDefinition) -> AgentSettings:
    """Like ``_strict`` but never fails: an old free-form row is shown with defaults so that it can
    be opened, fixed and saved. Publishing and running still use the strict reading."""
    try:
        return AgentSettings.model_validate(_row_config(row))
    except ValidationError:
        cfg = row.config
        return AgentSettings.model_construct(
            name=row.name,
            description=row.description or "",
            system_prompt=str(cfg.get("system_prompt", "")),
            provider=str(cfg.get("provider", "openai")),
            model=str(cfg.get("model", "")),
            temperature=0.2,
            allowed_tools=[],
            limits=AgentLimits(),
            execution_mode="approval",
            private_egress_override=False,
            delegates=[],
        )


def _version_settings(config: dict[str, Any]) -> AgentSettings:
    try:
        return AgentSettings.model_validate(config)
    except ValidationError:
        raise UnprocessableError("the Agent Version's configuration is not valid") from None


class AgentService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        registry: ToolRegistry,
        resolver: LLMProviderResolver,
    ) -> None:
        self._db = session
        self._scope = scope
        self._registry = registry
        self._resolver = resolver
        self._agents = AgentRepository(session, scope)
        self._versions = AgentVersionRepository(session, scope)
        self._grants = ToolGrantRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # -- reads ------------------------------------------------------------------------------

    def list_agents(
        self, *, include_archived: bool = False, limit: int = 100, offset: int = 0
    ) -> list[AgentResponse]:
        require(self._scope, Permission.AGENT_READ)
        rows = self._agents.page(include_archived=include_archived, limit=limit, offset=offset)
        return [self._response(row) for row in rows]

    def get(self, agent_id: uuid.UUID) -> AgentResponse:
        require(self._scope, Permission.AGENT_READ)
        return self._response(self._load(agent_id))

    def list_versions(
        self, agent_id: uuid.UUID, *, limit: int = VERSION_PAGE, offset: int = 0
    ) -> list[AgentVersionResponse]:
        require(self._scope, Permission.AGENT_READ)
        self._load(agent_id)
        rows = self._versions.page(agent_id, limit=limit, offset=offset)
        # each row is diffed against the version before it (one extra row at the page's end)
        previous = {
            r.version: r for r in self._versions.page(agent_id, limit=limit + 1, offset=offset)
        }
        return [self._version_response(r, previous.get(r.version - 1)) for r in rows]

    def get_version(self, agent_id: uuid.UUID, number: int) -> AgentVersionResponse:
        require(self._scope, Permission.AGENT_READ)
        self._load(agent_id)
        row = self._versions.by_number(agent_id, number)
        if row is None:
            raise NotFoundError("agent version")
        return self._version_response(row, self._versions.by_number(agent_id, number - 1))

    # -- Draft ------------------------------------------------------------------------------

    def create(self, body: AgentSettings) -> AgentResponse:
        require(self._scope, Permission.AGENT_WRITE)
        self._check_tools_exist(body)
        self._check_delegates_exist(body, None)
        if self._agents.count() >= MAX_AGENTS_PER_ORGANIZATION:
            raise ConflictError("agent limit reached")
        if self._agents.find_by_name(body.name) is not None:
            raise ConflictError("an Agent with this name already exists")
        row = self._agents.add(
            name=body.name,
            description=body.description,
            config=body.model_dump(mode="json"),
            created_by_id=self._scope.user_id,
        )
        self._audit.record(
            "agent.created", "agent", resource_id=row.id, details={"name": body.name}
        )
        self._commit_unique_name()
        return self._response(row)

    def save_draft(
        self, agent_id: uuid.UUID, body: AgentSettings, expected_revision: int | None
    ) -> AgentResponse:
        require(self._scope, Permission.AGENT_WRITE)
        if expected_revision is None:
            raise PreconditionRequiredError
        self._check_tools_exist(body)
        self._check_delegates_exist(body, agent_id)
        row = self._lock(agent_id)
        if row.revision != expected_revision:
            self._db.rollback()
            raise DraftConflictError
        self._write_draft(row, body)
        self._commit_unique_name()
        return self._response(row)

    def restore(self, agent_id: uuid.UUID, number: int) -> AgentResponse:
        """Copy an old Agent Version into the Draft. History is not touched."""
        require(self._scope, Permission.AGENT_WRITE)
        row = self._lock(agent_id)
        version = self._versions.by_number(agent_id, number)
        if version is None:
            raise NotFoundError("agent version")
        restored = _version_settings(version.config)
        self._check_override(restored)
        self._write_draft(row, restored)
        self._audit.record(
            "agent.restored", "agent", resource_id=row.id, details={"version": number}
        )
        self._commit_unique_name()
        return self._response(row)

    # -- publish ----------------------------------------------------------------------------

    def publish(
        self, agent_id: uuid.UUID, change_note: str | None, confirm_prompt_reviewed: bool = False
    ) -> AgentVersionResponse:
        require(self._scope, Permission.AGENT_WRITE)
        row = self._lock(agent_id)
        if row.status != "active":
            raise ConflictError("an archived Agent cannot be published")
        if row.imported_unreviewed and not confirm_prompt_reviewed:
            # ADR-030: a foreign prompt is published only after a person confirms they read it
            raise AgentPublishError(
                "REVIEW_CONFIRMATION_REQUIRED",
                "this Agent was imported: read its prompt and confirm before publishing",
            )
        settings = _strict(row)
        warnings = self._check_publishable(settings, agent_id)
        number = self._versions.latest_number(agent_id) + 1
        version = self._versions.add(
            agent_id=agent_id,
            version=number,
            config=settings.model_dump(mode="json"),
            published_by_id=self._scope.user_id,
            change_note=change_note,
        )
        row.imported_unreviewed = False  # cleared only by this explicit, confirmed publish
        self._audit.record(
            "agent.published",
            "agent",
            resource_id=agent_id,
            details={"version": number, "version_id": str(version.id)},
        )
        self._db.commit()
        response = self._version_response(version, self._versions.by_number(agent_id, number - 1))
        response.warnings = warnings
        return response

    def _check_publishable(self, settings: AgentSettings, agent_id: uuid.UUID) -> list[str]:
        """The stricter, publish-time rules (the save-time ones already hold for the Draft)."""
        tools = settings.allowed_tools
        if len(set(tools)) != len(tools):
            dupes = sorted({t for t in tools if tools.count(t) > 1})
            raise AgentPublishError("DUPLICATE_TOOL", "a tool is listed twice", dupes)
        granted = self._grants.names()
        missing = [t for t in tools if t not in granted]
        if missing:
            raise AgentPublishError(
                "TOOL_NOT_GRANTED",
                "a tool is not granted to this organization; ask an Admin to enable it",
                missing,
            )
        effective = effective_tools(tools, granted)
        if settings.execution_mode == "autonomous":
            risky = sensitive_tools(self._registry, effective)
            if risky:
                raise AgentPublishError(
                    "SENSITIVE_TOOL_IN_AUTONOMOUS_MODE",
                    "Autonomous mode cannot use a Sensitive Tool: switch mode or remove it",
                    risky,
                )
        needs = [Capability.JSON_OUTPUT, *([Capability.TOOL_CALLING] if tools else [])]
        try:  # ADR-023: Agent Version model fields -> RequestedProvider
            self._resolver.resolve_llm_provider(
                self._scope.organization_id,
                RequestedProvider(provider=settings.provider, model=settings.model),
                needs=needs,
            )
        except LLMCapabilityError as exc:
            raise AgentPublishError(
                "MODEL_MISSING_CAPABILITY",
                f"the model lacks a required capability: {', '.join(exc.missing)}",
            ) from None
        except LLMConfigurationError:
            raise AgentPublishError(
                "PROVIDER_NOT_CONFIGURED", "the model provider is not configured"
            ) from None
        decision = check_agent_tool_separation(  # ADR-031
            [self._registry.get(name) for name in effective], settings.private_egress_override
        )
        if not decision.allowed:
            raise AgentPublishError("SEPARATION_CHECK_FAILED", decision.reason or "", effective)
        return self._check_delegates_publishable(settings, agent_id, granted, effective)

    # -- delegation (ADR-025) ---------------------------------------------------------------

    def _check_delegates_exist(self, body: AgentSettings, agent_id: uuid.UUID | None) -> None:
        """Save time: every delegate is an Agent Version of this organization, not of this Agent
        itself, and no Agent is listed twice (the Tool name is ``agent.<name>``)."""
        seen: set[uuid.UUID] = set()
        for version_id in body.delegates:
            row = self._versions.get(version_id)
            if row is None:
                raise UnprocessableError("a delegate is not an Agent Version of this organization")
            if agent_id is not None and row.agent_id == agent_id:
                raise UnprocessableError("an Agent cannot delegate to itself")
            if row.agent_id in seen:
                raise UnprocessableError("an Agent can be listed as a delegate only once")
            seen.add(row.agent_id)

    def _delegate_tree(
        self, settings: AgentSettings, seen: frozenset[uuid.UUID], depth: int
    ) -> list[tuple[AgentVersion, AgentSettings]]:
        """The delegates a root could reach: its own, then theirs while ``depth`` allows."""
        found: list[tuple[AgentVersion, AgentSettings]] = []
        if depth <= 0:
            return found
        for version_id in settings.delegates:
            row = self._versions.get(version_id)
            if row is None or row.agent_id in seen:
                continue
            try:
                child = AgentSettings.model_validate(row.config)
            except ValidationError:
                continue
            found.append((row, child))
            found += self._delegate_tree(child, seen | {row.agent_id}, depth - 1)
        return found

    def _reaches(self, start: AgentSettings, target: uuid.UUID, seen: set[uuid.UUID]) -> bool:
        """Static cycle search over the whole ``delegates`` graph (not limited by depth)."""
        for version_id in start.delegates:
            row = self._versions.get(version_id)
            if row is None or row.id in seen:
                continue
            if row.agent_id == target:
                return True
            seen.add(row.id)
            try:
                child = AgentSettings.model_validate(row.config)
            except ValidationError:
                continue
            if self._reaches(child, target, seen):
                return True
        return False

    def _check_delegates_publishable(
        self,
        settings: AgentSettings,
        agent_id: uuid.UUID,
        granted: Collection[str],
        effective: list[str],
    ) -> list[str]:
        if not settings.delegates:
            return []
        if settings.limits.delegation_depth == 0:
            raise AgentPublishError(
                "DELEGATES_WITH_DEPTH_ZERO", "delegation depth is 0: remove the delegates"
            )
        for version_id in settings.delegates:
            row = self._versions.get(version_id)
            owner = None if row is None else self._agents.get(row.agent_id)
            if row is None or owner is None or owner.status != "active":
                raise AgentPublishError(
                    "DELEGATE_ARCHIVED",
                    "a delegate is archived or gone: pick another Agent Version",
                    [str(version_id)],
                )
        if self._reaches(settings, agent_id, set()):
            raise AgentPublishError(
                "DELEGATION_CYCLE", "the delegates lead back to this Agent: remove the cycle"
            )
        tree = self._delegate_tree(
            settings, frozenset({agent_id}), settings.limits.delegation_depth
        )
        if settings.execution_mode == "autonomous":
            risky = sorted(
                child.name
                for _, child in tree
                if child.execution_mode != "autonomous"
                or sensitive_tools(self._registry, effective_tools(child.allowed_tools, granted))
            )
            if risky:
                raise AgentPublishError(
                    "SENSITIVE_DELEGATE_IN_AUTONOMOUS_MODE",
                    "an Autonomous Agent may delegate only to Autonomous Agents with no "
                    "Sensitive Tool",
                    risky,
                )
        chain_tools = [
            *effective,
            *(t for _, child in tree for t in effective_tools(child.allowed_tools, granted)),
        ]
        decision = check_agent_tool_separation(  # ADR-025 + ADR-031: the chain is one Agent
            [self._registry.get(name) for name in dict.fromkeys(chain_tools)],
            settings.private_egress_override,
        )
        if not decision.allowed:
            raise AgentPublishError(
                "SEPARATION_CHECK_FAILED", decision.reason or "", sorted(set(chain_tools))
            )
        return [
            f"DELEGATE_TOOL_NOT_GRANTED: {child.name} uses {tool}"
            for _, child in tree
            for tool in child.allowed_tools
            if tool not in granted
        ]

    # -- archive and delete -------------------------------------------------------------------

    def archive(self, agent_id: uuid.UUID) -> AgentResponse:
        require(self._scope, Permission.AGENT_WRITE)
        row = self._lock(agent_id)
        if row.status != "archived":
            row.status = "archived"
            self._audit.record("agent.archived", "agent", resource_id=row.id)
        self._db.commit()
        return self._response(row)

    def delete(self, agent_id: uuid.UUID) -> None:
        """Only an Agent that was never published (so never referenced). Published versions are
        immutable history (database triggers), so an Agent that has any is archived instead."""
        require(self._scope, Permission.AGENT_DELETE)
        row = self._lock(agent_id)
        if self._agents.is_referenced(agent_id) or self._versions.count(agent_id) > 0:
            self._db.rollback()
            raise AgentInUseError
        self._audit.record("agent.deleted", "agent", resource_id=row.id, details={"name": row.name})
        self._agents.delete(agent_id)
        self._db.commit()

    # -- helpers ------------------------------------------------------------------------------

    def _load(self, agent_id: uuid.UUID) -> AgentDefinition:
        row = self._agents.get(agent_id)
        if row is None:
            raise NotFoundError("agent")
        return row

    def _lock(self, agent_id: uuid.UUID) -> AgentDefinition:
        row = self._agents.get_for_update(agent_id)
        if row is None:
            raise NotFoundError("agent")
        return row

    def _check_override(self, body: AgentSettings) -> None:
        if body.private_egress_override:  # ADR-031: only an Owner or Admin may set the override
            require(self._scope, Permission.AGENT_SEPARATION_OVERRIDE)

    def _check_tools_exist(self, body: AgentSettings) -> None:
        self._check_override(body)
        known = set(self._registry.names())
        unknown = sorted({t for t in body.allowed_tools if t not in known})
        if unknown:
            raise UnprocessableError(f"unknown tool: {', '.join(unknown)}")

    def _write_draft(self, row: AgentDefinition, body: AgentSettings) -> None:
        row.name = body.name
        row.description = body.description
        row.config = body.model_dump(mode="json")
        row.revision += 1
        self._db.flush()

    def _commit_unique_name(self) -> None:
        try:
            self._db.commit()
        except IntegrityError:
            self._db.rollback()
            raise ConflictError("an Agent with this name already exists") from None

    def _response(self, row: AgentDefinition) -> AgentResponse:
        self._db.refresh(row)
        return AgentResponse(
            id=row.id,
            name=row.name,
            description=row.description or "",
            status=row.status,
            revision=row.revision,
            draft=_for_display(row),
            latest_version=self._versions.latest_number(row.id) or None,
            created_at=row.created_at,
            updated_at=row.updated_at,
            imported_unreviewed=row.imported_unreviewed,
            source=row.source,
        )

    @staticmethod
    def _version_response(row: AgentVersion, previous: AgentVersion | None) -> AgentVersionResponse:
        diff: str | None = None
        if previous is not None:
            old = str(previous.config.get("system_prompt", "")).splitlines()
            new = str(row.config.get("system_prompt", "")).splitlines()
            diff = "\n".join(
                difflib.unified_diff(
                    old, new, f"v{previous.version}", f"v{row.version}", lineterm="", n=2
                )
            )
        return AgentVersionResponse(
            id=row.id,
            agent_id=row.agent_id,
            version=row.version,
            config=_version_settings(row.config),
            published_by_id=row.published_by_id,
            change_note=row.change_note,
            created_at=row.created_at,
            prompt_diff=diff,
        )
