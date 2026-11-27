"""Role-based access control. Default-deny: a role can do only what is listed for it here."""

from enum import StrEnum

from app.models.enums import Role
from app.repositories.scoped import OrgScope
from app.services.errors import PermissionDeniedError


class Permission(StrEnum):
    ORG_READ = "org:read"
    WORKFLOW_READ = "workflow:read"
    WORKFLOW_WRITE = "workflow:write"
    EXECUTION_READ = "execution:read"
    EXECUTION_RUN = "execution:run"  # start and cancel
    SCHEDULE_READ = "schedule:read"
    SCHEDULE_WRITE = "schedule:write"  # create, edit, enable, disable, delete
    MEMBERS_MANAGE = "members:manage"
    INVITATIONS_MANAGE = "invitations:manage"
    INTEGRATIONS_READ = "integrations:read"
    # ADR-033: configure the organization's Google app; see and revoke every connection (never use)
    INTEGRATIONS_MANAGE = "integrations:manage"
    # ADR-033: connect, check and disconnect one's OWN account (editors and up). Mailbox content is
    # never gated by a role: only the connection's owner may use it.
    INTEGRATIONS_CONNECT = "integrations:connect"
    USAGE_READ = "usage:read"
    BILLING_READ = "billing:read"  # plan, limits, provider state (admins and owners)
    BILLING_MANAGE = "billing:manage"  # change or cancel the plan (owners only)
    TOOLS_READ = "tools:read"
    TOOLS_MANAGE = "tools:manage"
    APPROVAL_READ = "approval:read"  # see pending and past approval requests (editors and up)
    APPROVAL_DECIDE = "approval:decide"  # approve or reject (admins and owners only)
    AGENT_READ = "agent:read"  # Agents, Agent Versions, history (ADR-020)
    AGENT_WRITE = "agent:write"  # create, edit the Draft, publish, restore, archive, Playground
    AGENT_DELETE = "agent:delete"  # delete an unreferenced Agent (admins and owners only)
    AGENT_SEPARATION_OVERRIDE = "agent:separation_override"  # ADR-031 override (admins, owners)
    LLM_PROVIDERS_READ = "llm_providers:read"  # list providers (never their keys)
    LLM_PROVIDERS_MANAGE = "llm_providers:manage"  # create, edit, delete, test (admins, owners)
    WEBHOOKS_READ = "webhooks:read"  # see webhooks, never their secret (every role)
    WEBHOOKS_MANAGE = "webhooks:manage"  # create, rotate, disable, enable, delete (admins up)
    MEMORY_READ = "memory:read"  # see org-wide and one's own entries, the setting (every role)
    MEMORY_MANAGE = "memory:manage"  # org switch, view and delete every entry (admins up, ADR-026)
    WORKFLOW_EXPORT = "workflow:export"  # ADR-030: a Bundle holds prompts (editors and up)
    TEMPLATES_READ = "templates:read"  # ADR-029: browse Templates (every role)
    TEMPLATES_MANAGE = "templates:manage"  # ADR-029: create, publish, delete (admins up)


_READ = {
    Permission.ORG_READ,
    Permission.WORKFLOW_READ,
    Permission.INTEGRATIONS_READ,
    Permission.EXECUTION_READ,
    Permission.SCHEDULE_READ,
    Permission.USAGE_READ,
    Permission.TOOLS_READ,
    Permission.AGENT_READ,
    Permission.LLM_PROVIDERS_READ,
    Permission.WEBHOOKS_READ,
    Permission.MEMORY_READ,
    Permission.TEMPLATES_READ,
}
_WRITE = _READ | {
    Permission.WORKFLOW_WRITE,
    Permission.EXECUTION_RUN,
    Permission.SCHEDULE_WRITE,
    Permission.APPROVAL_READ,
    Permission.INTEGRATIONS_CONNECT,
    Permission.AGENT_WRITE,
    Permission.WORKFLOW_EXPORT,
}
_ADMIN = _WRITE | {
    Permission.MEMBERS_MANAGE,
    Permission.INVITATIONS_MANAGE,
    Permission.INTEGRATIONS_MANAGE,
    Permission.BILLING_READ,
    Permission.TOOLS_MANAGE,
    Permission.APPROVAL_DECIDE,
    Permission.AGENT_DELETE,
    Permission.AGENT_SEPARATION_OVERRIDE,
    Permission.LLM_PROVIDERS_MANAGE,
    Permission.WEBHOOKS_MANAGE,
    Permission.MEMORY_MANAGE,
    Permission.TEMPLATES_MANAGE,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(_READ),
    Role.EDITOR: frozenset(_WRITE),
    Role.ADMIN: frozenset(_ADMIN),
    Role.OWNER: frozenset(_ADMIN | {Permission.BILLING_MANAGE}),
}


def require(scope: OrgScope, permission: Permission) -> None:
    """Raise PermissionDeniedError unless the scope's role (from the membership row) allows it."""
    if permission not in ROLE_PERMISSIONS.get(scope.role, frozenset()):
        raise PermissionDeniedError(f"{scope.role.value} may not {permission.value}")
