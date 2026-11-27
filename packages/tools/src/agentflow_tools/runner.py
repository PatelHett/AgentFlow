"""The single enforcement point: every tool call goes through ``ToolRunner.run``.

Order of checks: tool exists, organization grant, execution authorization, input schema,
idempotent replay (so a retry after a crash never needs the consumed approval again), approval for
sensitive side effects, connection of the same organization, execution
under a timeout, output schema. Every attempt, allowed or not, ends in the audit trail.
"""

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from agentflow_llm.untrusted import RedactionError, sanitize_structure
from agentflow_tools.errors import (
    ApprovalRequiredError,
    ConnectionUnavailableError,
    IdempotencyConflictError,
    Outcome,
    ToolError,
    ToolExecutionError,
    ToolInputError,
    ToolOutputError,
    ToolPermissionError,
    ToolTimeoutError,
)
from agentflow_tools.ports import (
    ApprovalVerifier,
    AuditEntry,
    AuditSink,
    ConnectionResolver,
    IdempotencyStore,
    RejectAllApprovals,
    StoredResult,
    ToolPermissions,
    ToolRequest,
)
from agentflow_tools.redaction import redact, redact_text
from agentflow_tools.registry import ToolRegistry
from agentflow_tools.spec import ResolvedConnection, ToolContext, ToolSpec, ToolUsage


def arguments_digest(tool: str, arguments: dict[str, Any]) -> str:
    """Stable fingerprint of a call, used for idempotency and to bind approvals to arguments."""
    canonical = json.dumps({"tool": tool, "arguments": arguments}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class ToolRun:
    output: dict[str, Any]
    usage: ToolUsage
    audit_details: dict[str, Any] = field(default_factory=dict)


class ToolRunner:
    def __init__(
        self,
        registry: ToolRegistry,
        permissions: ToolPermissions,
        audit: AuditSink,
        *,
        idempotency: IdempotencyStore | None = None,
        connections: ConnectionResolver | None = None,
        approvals: ApprovalVerifier | None = None,
    ) -> None:
        self.registry = registry
        self.permissions = permissions
        self.audit = audit
        self.idempotency = idempotency
        self.connections = connections
        self.approvals: ApprovalVerifier = approvals or RejectAllApprovals()

    async def run(self, request: ToolRequest, *, audit: bool = True) -> dict[str, Any]:
        """Run a tool. ``audit=False`` leaves the audit record to the caller (the agent gateway,
        whose runtime reports every attempt itself)."""
        return (await self.run_metered(request, audit=audit)).output

    async def run_metered(self, request: ToolRequest, *, audit: bool = True) -> ToolRun:
        """Like ``run`` but also returns the language-model usage the call incurred, which the
        ``action.tool`` handler writes into the step's usage (a replay incurs none)."""
        started = time.monotonic()
        try:
            result, replayed, usage, details = await self._run(request)
        except ToolError as exc:
            if audit:
                await self.record(request, exc.outcome, started, reason=str(exc))
            raise
        if audit:
            await self.record(
                request, "replayed" if replayed else "succeeded", started, details=details
            )
        return ToolRun(result, usage, details)

    async def needs_approval(self, request: ToolRequest) -> bool:
        """Whether this exact call is a sensitive side effect that needs a person's approval.
        Raises like ``run`` for an unknown tool, a missing grant or invalid arguments."""
        spec = self.registry.get(request.tool)
        await self._authorize(request)
        return self._approval_needed(spec, request, self._validate_input(spec, request.arguments))

    @staticmethod
    def _approval_needed(spec: ToolSpec, request: ToolRequest, data: BaseModel) -> bool:
        """The tool's own rule, or the ADR-031 override: every egress call needs an approval."""
        return spec.needs_approval(data) or (request.force_egress_approval and spec.egress)

    async def authorize(self, request: ToolRequest) -> None:
        """Raise unless the tool exists and the organization and execution may use it."""
        self.registry.get(request.tool)
        await self._authorize(request)

    async def record(
        self,
        request: ToolRequest,
        outcome: Outcome,
        started: float | None = None,
        *,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        identity = request.identity
        try:
            reason_text = redact_text(reason) if reason else None
            arguments = redact(self._audited_arguments(request))
        except RedactionError:
            # Fail closed (ADR-031): the record is dropped and the call fails.
            raise ToolExecutionError(
                "a logging error occurred; the action was not completed", retryable=False
            ) from None
        entry = AuditEntry(
            organization_id=identity.organization_id,
            tool=request.tool,
            outcome=outcome,
            actor=identity.actor,
            execution_id=identity.execution_id,
            node_id=identity.node_id,
            actor_user_id=identity.actor_user_id,
            reason=reason_text,
            arguments=arguments,
            connection_id=request.connection_id,
            idempotency_key=request.idempotency_key,
            duration_ms=None if started is None else int((time.monotonic() - started) * 1000),
            agent_version_id=identity.agent_version_id,
            details=details or {},
        )
        try:
            await self.audit.record(entry)
        except Exception as exc:
            raise ToolExecutionError("the audit trail is unavailable", retryable=True) from exc

    def _audited_arguments(self, request: ToolRequest) -> dict[str, Any]:
        try:
            spec = self.registry.get(request.tool)
        except ToolError:
            return request.arguments
        if spec.audit_arguments is None:
            return request.arguments
        return spec.audit_arguments(request.arguments)

    # -- pipeline ---------------------------------------------------------------------------

    async def _run(
        self, request: ToolRequest
    ) -> tuple[dict[str, Any], bool, ToolUsage, dict[str, Any]]:
        spec = self.registry.get(request.tool)
        await self._authorize(request)
        data = self._validate_input(spec, request.arguments)
        digest = arguments_digest(spec.name, request.arguments)
        # Replay BEFORE the approval check: the grant is single use and consumed by the first
        # attempt, so a retry after a crash (side effect done, result stored) must get the stored
        # result instead of a denial. A stored result exists only for a call that was approved.
        replay = await self._replay(spec, request, digest)
        if replay is not None:
            return replay, True, ToolUsage(), {}
        await self._check_approval(spec, request, data)
        connection = await self._resolve_connection(spec, request)
        identity = request.identity
        context = ToolContext(
            identity.organization_id,
            identity.execution_id,
            connection,
            node_id=identity.node_id,
            agent_version_id=identity.agent_version_id,
            source_labels=request.source_labels,
        )
        output = await self._execute(spec, context, data)
        # ADR-031: every Tool output is Untrusted Content; normalise it at the output boundary.
        result: dict[str, Any] = sanitize_structure(output.model_dump(mode="json"))
        key = request.idempotency_key
        if self.idempotency is not None and spec.idempotent and key is not None:
            # Persisted redacted: a replay returns the redacted copy, never a stored secret.
            stored = StoredResult(digest, redact(result, complete=True))
            await self.idempotency.put(identity.organization_id, spec.name, key, stored)
        return result, False, context.usage, context.audit_details

    async def _authorize(self, request: ToolRequest) -> None:
        identity = request.identity
        if not await self.permissions.is_granted(identity.organization_id, request.tool):
            raise ToolPermissionError(f"tool {request.tool!r} is not enabled for this organization")
        allowed = identity.authorized_tools
        if allowed is not None and request.tool not in allowed:
            raise ToolPermissionError(f"this execution is not authorized to use {request.tool!r}")

    async def _check_approval(self, spec: ToolSpec, request: ToolRequest, data: BaseModel) -> None:
        if not self._approval_needed(spec, request, data):
            return
        grant = request.approval
        digest = arguments_digest(spec.name, request.arguments)
        if grant is None or not await self.approvals.verify(
            request.identity.organization_id,
            grant,
            spec.name,
            digest,
            request.identity.execution_id,
        ):
            raise ApprovalRequiredError(f"tool {spec.name!r} needs an approval for this action")

    async def _replay(
        self, spec: ToolSpec, request: ToolRequest, digest: str
    ) -> dict[str, Any] | None:
        key = request.idempotency_key
        if self.idempotency is None or not spec.idempotent or key is None:
            return None
        stored = await self.idempotency.get(request.identity.organization_id, spec.name, key)
        if stored is None:
            return None
        if stored.request_hash != digest:
            raise IdempotencyConflictError("the idempotency key was used with different arguments")
        return stored.result

    async def _resolve_connection(
        self, spec: ToolSpec, request: ToolRequest
    ) -> ResolvedConnection | None:
        if spec.connection_kind is None:
            return None
        if request.connection_id is None or self.connections is None:
            raise ConnectionUnavailableError(
                f"tool {spec.name} needs a {spec.connection_kind} connection"
            )
        return await self.connections.resolve(
            request.identity.organization_id,
            request.connection_id,
            spec.connection_kind,
            execution_id=request.identity.execution_id,
            acting_user_id=request.identity.actor_user_id,
        )

    @staticmethod
    def _validate_input(spec: ToolSpec, arguments: dict[str, Any]) -> BaseModel:
        try:
            return spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in e["loc"]) or "<root>" for e in exc.errors()})
            raise ToolInputError(
                f"invalid arguments for {spec.name}: {', '.join(fields)}"
            ) from None

    @staticmethod
    async def _execute(spec: ToolSpec, context: ToolContext, data: BaseModel) -> BaseModel:
        try:
            async with asyncio.timeout(spec.timeout_seconds):
                output = await spec.handler(context, data)
        except TimeoutError:
            raise ToolTimeoutError(f"tool {spec.name} exceeded {spec.timeout_seconds:g}s") from None
        except ToolError:
            raise
        except Exception as exc:
            raise ToolExecutionError(f"tool {spec.name} failed: {type(exc).__name__}") from exc
        if not isinstance(output, spec.output_model):
            raise ToolOutputError(f"tool {spec.name} returned an invalid output")
        return output
