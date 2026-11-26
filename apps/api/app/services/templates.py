"""Workflow Templates (ADR-029): built-in ones from the repository, organization ones saved from a
Workflow, and cloning. A clone is a fresh copy in one transaction: new Workflow, new Agents with
Agent Version 1, a first Workflow Version, Connections unbound, nothing executed."""

import datetime as dt
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from agentflow_tools import ToolRegistry
from agentflow_tools.agent_config import MAX_AGENTS_PER_ORGANIZATION
from app.models import WorkflowTemplate
from app.repositories.agents import AgentRepository, AgentVersionRepository
from app.repositories.bundles import (
    WorkflowNameRepository,
    WorkflowTemplateRepository,
)
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    ProjectRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.schemas.bundles import (
    BundleIssue,
    CloneReport,
    CloneReportItem,
    RequiredTool,
    TemplateCreate,
    TemplateList,
    TemplateRequires,
    TemplateSummary,
)
from app.services.authorization import Permission, require
from app.services.bundle_check import (
    PENDING_CODES,
    BundleChecker,
    CheckedBundle,
    agent_settings,
    rewrite_agent_keys,
)
from app.services.bundle_format import BundleError
from app.services.bundles import BundleExporter, build_bundle, unique_name
from app.services.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.services.template_catalog import BuiltinCatalog, BuiltinTemplate
from app.services.tools import ToolService
from workflow_schema import Severity, WorkflowGraph
from workflow_validation import validate

MAX_ORG_TEMPLATES = 50
MAX_CLONES_PER_HOUR = 30
PAGE_SIZE = 25
_INTEGRITY_CODES = {"bundle_integrity_mismatch", "bundle_schema_invalid", "bundle_malformed"}


def _summary(row: WorkflowTemplate) -> TemplateSummary:
    bundle = row.bundle
    return TemplateSummary(
        kind="organization",
        id=str(row.id),
        title=row.name,
        description=row.description,
        requires=TemplateRequires(tools=list(bundle.get("tools", []))),
        published=row.published_at is not None,
        created_at=row.created_at,
    )


def _builtin_summary(template: BuiltinTemplate) -> TemplateSummary:
    meta = template.meta
    return TemplateSummary(
        kind="built-in",
        id=meta.slug,
        title=meta.title,
        description=meta.description,
        template_version=meta.template_version,
        requires=meta.requires,
    )


class TemplateService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        registry: ToolRegistry,
        catalog: BuiltinCatalog,
    ) -> None:
        self._db = session
        self._scope = scope
        self._registry = registry
        self._catalog = catalog
        self._tools = ToolService(session, scope, registry)
        self._checker = BundleChecker(self._tools, registry)
        self._exporter = BundleExporter(session, scope)
        self._templates = WorkflowTemplateRepository(session, scope)
        self._projects = ProjectRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._agents = AgentRepository(session, scope)
        self._agent_versions = AgentVersionRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._names = WorkflowNameRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # -- browse -----------------------------------------------------------------------------

    def list(self, *, limit: int = PAGE_SIZE, offset: int = 0) -> TemplateList:
        require(self._scope, Permission.TEMPLATES_READ)
        can_manage = self._can_manage()
        rows = self._templates.page(published_only=not can_manage, limit=limit, offset=offset)
        return TemplateList(
            builtin=[_builtin_summary(t) for t in self._catalog.listed(self._registry)],
            organization=[_summary(r) for r in rows],
        )

    def _can_manage(self) -> bool:
        try:
            require(self._scope, Permission.TEMPLATES_MANAGE)
        except PermissionDeniedError:
            return False
        return True

    # -- organization Templates (Admin and Owner) ---------------------------------------------

    def create(self, body: TemplateCreate) -> TemplateSummary:
        require(self._scope, Permission.TEMPLATES_MANAGE)
        if self._templates.count() >= MAX_ORG_TEMPLATES:
            raise BundleError(
                409,
                "template_limit_reached",
                "the organization Template limit is reached; delete one first",
                extra={"limit": MAX_ORG_TEMPLATES},
            )
        if self._templates.find_by_name(body.name) is not None:
            raise ConflictError("a Template with this name already exists")
        workflow, version = self._exporter.load(body.workflow_id, body.version_number)
        bundle = build_bundle(
            name=workflow.name,
            description=workflow.description or "",
            definition=dict(version.definition),
            agent_versions=self._exporter.agent_versions_of(version.definition),
            refusal_code="template_contains_secret",
        )
        row = self._templates.add(
            name=body.name,
            description=body.description,
            bundle=bundle,
            source_workflow_id=workflow.id,
            source_workflow_version_id=version.id,
            created_by_id=self._scope.user_id,
        )
        self._audit.record(
            "template.created", "template", resource_id=row.id, details={"name": body.name}
        )
        self._db.commit()
        return _summary(row)

    def _manage(self, template_id: uuid.UUID) -> WorkflowTemplate:
        require(self._scope, Permission.TEMPLATES_MANAGE)
        row = self._templates.get(template_id)
        if row is None:
            raise BundleError(404, "template_not_found", "not found")
        return row

    def publish(self, template_id: uuid.UUID) -> TemplateSummary:
        row = self._manage(template_id)
        if row.published_at is None:
            row.published_at = dt.datetime.now(dt.UTC)
            self._audit.record("template.published", "template", resource_id=row.id)
        self._db.commit()
        return _summary(row)

    def unpublish(self, template_id: uuid.UUID) -> TemplateSummary:
        row = self._manage(template_id)
        if row.published_at is not None:
            row.published_at = None
            self._audit.record("template.unpublished", "template", resource_id=row.id)
        self._db.commit()
        return _summary(row)

    def delete(self, template_id: uuid.UUID) -> None:
        row = self._manage(template_id)
        self._audit.record(
            "template.deleted", "template", resource_id=row.id, details={"name": row.name}
        )
        self._templates.delete(row.id)
        self._db.commit()

    # -- origin ---------------------------------------------------------------------------------

    def origin(self, workflow_id: uuid.UUID) -> dict[str, Any]:
        require(self._scope, Permission.WORKFLOW_READ)
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        origin: dict[str, Any] = dict(workflow.origin or {})
        latest = None
        if origin.get("source") == "built-in":
            latest = self._catalog.latest_version(str(origin.get("slug")))
        mine = origin.get("template_version")
        return {
            **origin,
            "latest_version": latest,
            "newer_version_exists": bool(latest and isinstance(mine, int) and latest > mine),
        }

    # -- cloning --------------------------------------------------------------------------------

    def clone_builtin(
        self, slug: str, project_id: uuid.UUID, template_version: int | None
    ) -> CloneReport:
        require(self._scope, Permission.WORKFLOW_WRITE)
        template = self._catalog.get(slug, template_version)
        origin = {
            "kind": "template",
            "source": "built-in",
            "slug": template.meta.slug,
            "template_version": template.meta.template_version,
        }
        return self._clone(project_id, template.bundle, origin, "built-in", template.meta.title)

    def clone_organization(self, template_id: uuid.UUID, project_id: uuid.UUID) -> CloneReport:
        require(self._scope, Permission.WORKFLOW_WRITE)
        row = self._templates.get(template_id)
        # a draft Template is visible to those who manage Templates only
        if row is None or (row.published_at is None and not self._can_manage()):
            raise BundleError(404, "template_not_found", "not found")
        origin = {"kind": "template", "source": "organization", "template_id": str(row.id)}
        return self._clone(project_id, row.bundle, origin, f"template:{row.id}", row.name)

    def _clone(
        self,
        project_id: uuid.UUID,
        bundle: dict[str, Any],
        origin: dict[str, Any],
        source: str,
        title: str,
    ) -> CloneReport:
        if self._projects.get(project_id) is None:
            raise NotFoundError("project")
        if self._templates.clones_last_hour() >= MAX_CLONES_PER_HOUR:
            raise BundleError(429, "clone_rate_limited", "too many clones", retry_after=3600)
        try:
            checked = self._checker.check(bundle)  # ADR-030 pipeline steps 4 to 7
        except BundleError as exc:
            if exc.code in _INTEGRITY_CODES:
                raise BundleError(500, "template_corrupt", "This Template is unavailable") from None
            if exc.code == "bundle_validation_failed":
                raise BundleError(
                    422,
                    "clone_validation_failed",
                    "the Template did not pass validation",
                    issues=exc.issues,
                ) from None
            raise
        try:
            report = self._write(project_id, checked, origin, source, title)
            self._db.commit()
        except BundleError:
            self._db.rollback()
            raise
        except Exception:
            self._db.rollback()
            raise BundleError(500, "clone_failed", "the clone could not be saved") from None
        return report

    def _write(
        self,
        project_id: uuid.UUID,
        checked: CheckedBundle,
        origin: dict[str, Any],
        source: str,
        title: str,
    ) -> CloneReport:
        bundle = checked.bundle
        if self._agents.count() + len(bundle.agents) > MAX_AGENTS_PER_ORGANIZATION:
            raise BundleError(409, "agent_limit_reached", "the Agent limit is reached")
        taken = self._names.agent_names()
        version_ids: dict[str, str] = {}
        for agent in bundle.agents:
            settings = agent_settings(agent)
            name = unique_name(settings.name, taken, "copy")
            taken.add(name)
            config = settings.model_copy(update={"name": name}).model_dump(mode="json")
            row = self._agents.add(
                name=name,
                description=settings.description,
                config=config,
                created_by_id=self._scope.user_id,
                source=source,
                imported_unreviewed=False,  # built-in and own-organization prompts are reviewed
            )
            agent_version = self._agent_versions.add(
                agent_id=row.id,
                version=1,
                config=config,
                published_by_id=self._scope.user_id,
                change_note=f"Cloned from Template {title}"[:500],
            )
            version_ids[agent.key] = str(agent_version.id)
        definition = rewrite_agent_keys(checked.definition, version_ids)
        try:
            WorkflowGraph.model_validate(definition)
        except ValidationError:
            raise BundleError(
                422, "clone_validation_failed", "the Template graph is not valid"
            ) from None
        report = validate(definition, self._tools.validation_context(definition))
        blocking = [
            i for i in report.issues if i.severity is Severity.ERROR and i.code not in PENDING_CODES
        ]
        if blocking:
            raise BundleError(
                422,
                "clone_validation_failed",
                "the Template did not pass validation",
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
        name = unique_name(bundle.workflow.name, self._names.workflow_names(project_id), "copy")
        workflow = self._workflows.add(
            project_id=project_id,
            name=name,
            description=bundle.workflow.description,
            created_by_id=self._scope.user_id,
            origin=origin,
        )
        version = self._versions.create_next(workflow.id, definition)
        self._audit.record(
            "template.cloned",
            "workflow",
            resource_id=workflow.id,
            details={**origin, "workflow_version": version.version_number},
        )
        granted = {t.name for t in self._tools.validation_context().tools if t.granted}
        registered = set(self._registry.names())
        used = checked.required_tools
        unbound = self._checker.unbound(definition, report, [])
        items = [
            CloneReportItem(
                kind="tool_not_granted",
                name=tool,
                message=f"{tool} is not granted: ask an Admin or Owner to Grant it.",
            )
            for tool in used
            if tool in registered and tool not in granted
        ] + [
            CloneReportItem(
                kind="connection_unbound",
                name=c.node_id,
                message=f"Node {c.node_id!r} needs a Connection for {c.needs}: bind one.",
            )
            for c in unbound
        ]
        return CloneReport(
            workflow_id=workflow.id,
            workflow_name=name,
            version_number=version.version_number,
            origin=origin,
            required_tools=[
                RequiredTool(name=t, registered=t in registered, granted=t in granted) for t in used
            ],
            items=items,
            warnings=checked.warnings,
        )
