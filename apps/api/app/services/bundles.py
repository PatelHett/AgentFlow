"""Workflow export and import (ADR-030).

Export turns one Workflow Version into a Bundle. Import treats a Bundle as Untrusted Content
(ADR-031): size, strict parse, strict schema, limits, integrity, then the ADR-005 schema and the
ADR-007 validator, all before anything is written, and nothing is ever executed.
"""

import copy
import datetime as dt
import hashlib
import re
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from agentflow_tools import ToolRegistry
from agentflow_tools.agent_config import MAX_AGENTS_PER_ORGANIZATION, AgentSettings
from app.models import AgentVersion, Workflow, WorkflowImport, WorkflowVersion
from app.repositories.agents import AgentRepository, AgentVersionRepository
from app.repositories.bundles import WorkflowImportRepository, WorkflowNameRepository
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    ProjectRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.schemas.bundles import (
    BUNDLE_SCHEMA_VERSION,
    BundleIssue,
    FinishResponse,
    ImportedAgent,
    ImportResponse,
    ImportStatusResponse,
)
from app.services.authorization import Permission, require
from app.services.bundle_check import (
    PENDING_CODES,
    BundleChecker,
    CheckedBundle,
    agent_settings,
    rewrite_agent_keys,
)
from app.services.bundle_format import (
    BundleError,
    agent_refs,
    bundle_hash,
    check_limits,
    derive_tools,
    find_secret,
    nodes_of,
    seal,
    strip_connection_ids,
)
from app.services.errors import NotFoundError
from app.services.tools import ToolService
from workflow_schema import Severity, WorkflowGraph
from workflow_validation import validate

MAX_IMPORTS_PER_HOUR = 20


def unique_name(base: str, taken: set[str], suffix: str = "imported") -> str:
    """``base``, then ``base (imported)``, then ``base (imported 2)`` ... within 200 characters."""
    if base not in taken:
        return base
    for n in range(1, 10_000):
        tag = f" ({suffix})" if n == 1 else f" ({suffix} {n})"
        candidate = base[: 200 - len(tag)] + tag
        if candidate not in taken:
            return candidate
    raise BundleError(409, "name_unavailable", "no free name")


_KEY_CLEAN = re.compile(r"[^a-z0-9_-]+")


def agent_key_for(name: str, taken: set[str]) -> str:
    """A bundle-local key (``^[a-z][a-z0-9_-]{0,63}$``) derived from the Agent's name."""
    base = _KEY_CLEAN.sub("-", name.lower()).strip("-_") or "agent"
    if not base[0].isalpha():
        base = f"agent-{base}"
    base = base[:60]
    key, n = base, 2
    while key in taken:
        key = f"{base}-{n}"
        n += 1
    taken.add(key)
    return key


def _agent_entry(key: str, config: dict[str, Any]) -> dict[str, Any]:
    settings = AgentSettings.model_validate(config)
    return {
        "key": key,
        "name": settings.name,
        "description": settings.description,
        "config": {
            "system_prompt": settings.system_prompt,
            "provider": settings.provider,
            "model": settings.model,
            "temperature": settings.temperature,
            "tools": list(settings.allowed_tools),
            "limits": settings.limits.model_dump(),
            "execution_mode": settings.execution_mode,
        },
    }


def build_bundle(
    *,
    name: str,
    description: str,
    definition: dict[str, Any],
    agent_versions: dict[str, AgentVersion],
    refusal_code: str,
) -> dict[str, Any]:
    """The sealed Bundle for a stored definition. ``agent_versions`` maps ``agent_version_id`` to
    the Agent Version row of the caller's organization. Refuses (typed errors) a definition that
    fails the strict schema, an over-limit Workflow and a detectable secret."""
    try:
        WorkflowGraph.model_validate(definition)
    except ValidationError:
        raise BundleError(
            422, "bundle_schema_invalid", "the workflow definition is not a valid graph"
        ) from None
    stripped, _ = strip_connection_ids(definition)
    taken: set[str] = set()
    keys: dict[str, str] = {}
    agents: list[dict[str, Any]] = []
    for node in nodes_of(stripped):
        for ref in agent_refs(node):
            version_id = ref.pop("agent_version_id")
            if version_id not in keys:
                row = agent_versions.get(version_id)
                if row is None:
                    raise BundleError(
                        422,
                        "bundle_validation_failed",
                        "an Agent Version of this Workflow is not available",
                        issues=[
                            BundleIssue(
                                code="UNKNOWN_AGENT_VERSION",
                                severity="error",
                                message=(
                                    f"Node {node.get('id')!r} references an unknown Agent Version."
                                ),
                                node_id=str(node.get("id")),
                                suggested_resolution=(
                                    "Select an Agent Version of this organization."
                                ),
                            )
                        ],
                    )
                keys[version_id] = agent_key_for(str(row.config.get("name", "agent")), taken)
                agents.append(_agent_entry(keys[version_id], row.config))
            ref["agent_key"] = keys[version_id]
    unsealed: dict[str, Any] = {
        "bundle_schema_version": BUNDLE_SCHEMA_VERSION,
        "workflow": {"name": name, "description": description, "definition": stripped},
        "agents": agents,
        "tools": [],
    }
    unsealed["tools"] = derive_tools(unsealed)
    check_limits(unsealed)  # the same limits as import
    path = find_secret(unsealed)
    if path is not None:
        raise BundleError(
            422, refusal_code, "a secret was detected; remove it first", extra={"path": path}
        )
    return seal(unsealed)


class BundleExporter:
    """Reads one Workflow Version and builds its Bundle (Editor and above)."""

    def __init__(self, session: Session, scope: OrgScope) -> None:
        self._db = session
        self._scope = scope
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._agent_versions = AgentVersionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def load(
        self, workflow_id: uuid.UUID, version_number: int | None
    ) -> tuple[Workflow, WorkflowVersion]:
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        row = (
            self._versions.latest_for_workflow(workflow_id)
            if version_number is None
            else self._versions.get_by_number(workflow_id, version_number)
        )
        if row is None:
            raise NotFoundError("workflow version")
        return workflow, row

    def agent_versions_of(self, definition: dict[str, Any]) -> dict[str, AgentVersion]:
        ids: list[uuid.UUID] = []
        for node in nodes_of(definition):
            for ref in agent_refs(node):
                try:
                    ids.append(uuid.UUID(str(ref.get("agent_version_id"))))
                except ValueError:
                    continue
        return {str(r.id): r for r in self._agent_versions.by_ids(ids)}

    def export(
        self, workflow_id: uuid.UUID, version_number: int | None, *, refusal_code: str
    ) -> dict[str, Any]:
        workflow, version = self.load(workflow_id, version_number)
        bundle = build_bundle(
            name=workflow.name,
            description=workflow.description or "",
            definition=copy.deepcopy(version.definition),
            agent_versions=self.agent_versions_of(version.definition),
            refusal_code=refusal_code,
        )
        self._audit.record(
            "workflow.exported",
            "workflow_version",
            resource_id=version.id,
            details={"bundle_hash": bundle_hash(bundle), "version_number": version.version_number},
        )
        self._db.commit()
        return bundle


class BundleService:
    def __init__(self, session: Session, scope: OrgScope, registry: ToolRegistry) -> None:
        self._db = session
        self._scope = scope
        self._registry = registry
        self._exporter = BundleExporter(session, scope)
        self._tools = ToolService(session, scope, registry)
        self._checker = BundleChecker(self._tools, registry)
        self._projects = ProjectRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._agents = AgentRepository(session, scope)
        self._agent_versions = AgentVersionRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._imports = WorkflowImportRepository(session, scope)
        self._names = WorkflowNameRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # -- export -----------------------------------------------------------------------------

    def export(self, workflow_id: uuid.UUID, version_number: int | None) -> dict[str, Any]:
        require(self._scope, Permission.WORKFLOW_EXPORT)
        return self._exporter.export(
            workflow_id, version_number, refusal_code="export_contains_secret"
        )

    # -- import -----------------------------------------------------------------------------

    def import_bundle(self, project_id: uuid.UUID, raw: bytes) -> ImportResponse:
        require(self._scope, Permission.WORKFLOW_WRITE)  # step 1
        project = self._projects.get(project_id)
        if project is None:
            raise NotFoundError("project")
        self._rate_limit()
        try:
            checked = self._checker.check(raw)  # steps 2 to 7
        except BundleError as exc:
            self._audit.record(
                "workflow.import_rejected",
                "workflow",
                details={"code": exc.code, "body_sha256": hashlib.sha256(raw).hexdigest()},
            )
            self._db.commit()
            raise
        try:  # step 8: one transaction
            response = self._write(project_id, checked)
            self._db.commit()
        except BundleError:
            self._db.rollback()
            raise
        except Exception:
            self._db.rollback()
            raise BundleError(500, "import_failed", "the import could not be saved") from None
        return response

    def _rate_limit(self) -> None:
        if self._imports.count_last_hour() >= MAX_IMPORTS_PER_HOUR:
            raise BundleError(
                429,
                "import_rate_limited",
                "too many imports",
                retry_after=self._imports.seconds_until_slot(),
            )

    def _write(self, project_id: uuid.UUID, checked: CheckedBundle) -> ImportResponse:
        bundle = checked.bundle
        if self._agents.count() + len(bundle.agents) > MAX_AGENTS_PER_ORGANIZATION:
            raise BundleError(
                409, "agent_limit_reached", "the organization's Agent limit is reached"
            )
        name = unique_name(bundle.workflow.name, self._names.workflow_names(project_id))
        workflow = self._workflows.add(
            project_id=project_id,
            name=name,
            description=bundle.workflow.description,
            created_by_id=self._scope.user_id,
            origin={"kind": "import", "bundle_hash": checked.hash},
        )
        taken = self._names.agent_names()
        created: list[ImportedAgent] = []
        agent_ids: dict[str, str] = {}
        for agent in bundle.agents:
            settings = agent_settings(agent)
            agent_name = unique_name(settings.name, taken)
            taken.add(agent_name)
            config = settings.model_copy(update={"name": agent_name}).model_dump(mode="json")
            row = self._agents.add(
                name=agent_name,
                description=settings.description,
                config=config,
                created_by_id=self._scope.user_id,
                source="import",
                imported_unreviewed=True,
            )
            agent_ids[agent.key] = str(row.id)
            created.append(
                ImportedAgent(
                    key=agent.key,
                    agent_id=row.id,
                    name=agent_name,
                    status="draft",
                    imported_unreviewed=True,
                )
            )
        record = self._imports.add(
            workflow_id=workflow.id,
            imported_by_id=self._scope.user_id,
            bundle_hash=checked.hash,
            bundle_schema_version=bundle.bundle_schema_version,
            definition=checked.definition,
            agent_ids=agent_ids,
        )
        self._audit.record(
            "workflow.imported",
            "workflow",
            resource_id=workflow.id,
            details={"bundle_hash": checked.hash, "import_id": str(record.id)},
        )
        return ImportResponse(
            import_id=record.id,
            workflow_id=workflow.id,
            workflow_name=name,
            status="awaiting_agents",
            bundle_hash=checked.hash,
            agents=created,
            warnings=checked.warnings,
            unbound_connections=checked.unbound,
            tools_not_granted=checked.tools_not_granted,
        )

    # -- finish import ----------------------------------------------------------------------

    def get_import(self, import_id: uuid.UUID) -> ImportStatusResponse:
        require(self._scope, Permission.WORKFLOW_READ)
        record = self._imports.get(import_id)
        if record is None:
            raise NotFoundError("import")
        return ImportStatusResponse(
            import_id=record.id,
            workflow_id=record.workflow_id,
            status="finished" if record.finished_at else "awaiting_agents",
            agents=self._agent_states(record),
            created_at=record.created_at,
        )

    def _agent_states(self, record: WorkflowImport) -> list[ImportedAgent]:
        states = []
        for key, raw_id in sorted(record.agent_ids.items()):
            agent_id = uuid.UUID(raw_id)
            row = self._agents.get(agent_id)
            if row is None:
                continue
            states.append(
                ImportedAgent(
                    key=key,
                    agent_id=agent_id,
                    name=row.name,
                    status="published" if self._agent_versions.latest_number(agent_id) else "draft",
                    imported_unreviewed=row.imported_unreviewed,
                )
            )
        return states

    def finish_import(self, import_id: uuid.UUID) -> FinishResponse:
        """Rewrite each ``agent_key`` to the new Agent Version, re-validate and save Workflow
        Version 1. Only possible once a person has published every imported Agent."""
        require(self._scope, Permission.WORKFLOW_WRITE)
        record = self._imports.get_for_update(import_id)
        if record is None:
            raise NotFoundError("import")
        if record.finished_at is not None:
            self._db.rollback()
            raise BundleError(409, "import_already_finished", "this import is already finished")
        ids: dict[str, str] = {}
        waiting: list[str] = []
        for key, raw_id in record.agent_ids.items():
            version = self._agent_versions.latest(uuid.UUID(raw_id))
            if version is None:
                waiting.append(key)
            else:
                ids[key] = str(version.id)
        if waiting:
            self._db.rollback()
            raise BundleError(
                409,
                "agents_not_published",
                "publish every imported Agent first",
                extra={"agents": sorted(waiting)},
            )
        definition = rewrite_agent_keys(record.definition, ids)
        try:
            WorkflowGraph.model_validate(definition)
        except ValidationError:
            self._db.rollback()
            raise BundleError(
                422, "bundle_schema_invalid", "the stored graph is not valid"
            ) from None
        report = validate(definition, self._tools.validation_context(definition))
        blocking = [
            i for i in report.issues if i.severity is Severity.ERROR and i.code not in PENDING_CODES
        ]
        if blocking:
            self._db.rollback()
            raise BundleError(
                422,
                "bundle_validation_failed",
                "the Workflow did not pass validation",
                issues=[
                    BundleIssue(
                        code=i.code.value,
                        severity="error",
                        message=i.message,
                        node_id=i.node_id,
                        suggested_resolution=i.suggested_resolution,
                    )
                    for i in blocking
                ],
            )
        version_row = self._versions.create_next(record.workflow_id, definition)
        record.workflow_version_id = version_row.id
        record.finished_at = dt.datetime.now(dt.UTC)
        self._audit.record(
            "workflow.import_finished",
            "workflow",
            resource_id=record.workflow_id,
            details={"import_id": str(record.id), "version_number": version_row.version_number},
        )
        self._db.commit()
        used = {
            str(n["config"]["tool"]) for n in nodes_of(definition) if n.get("type") == "action.tool"
        }
        for raw_id in record.agent_ids.values():
            latest = self._agent_versions.latest(uuid.UUID(raw_id))
            if latest is not None:
                used.update(str(t) for t in latest.config.get("allowed_tools", []))
        return FinishResponse(
            import_id=record.id,
            workflow_id=record.workflow_id,
            version_number=version_row.version_number,
            warnings=[
                BundleIssue(
                    code=i.code.value,
                    severity="warning",
                    message=i.message,
                    node_id=i.node_id,
                    suggested_resolution=i.suggested_resolution,
                )
                for i in report.issues
                if i.severity is Severity.WARNING
            ],
            unbound_connections=self._checker.unbound(definition, report, []),
            tools_not_granted=self._checker.not_granted(sorted(used)),
        )
