"""Shared helpers for the tool registry tests: sample tools and a fully in-memory runner."""

import datetime
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentflow_integrations import Connector, MockCalendarConnector, MockMailConnector, TokenSet
from agentflow_llm import LLMProvider, MockProvider
from agentflow_tools import (
    InMemoryAuditSink,
    InMemoryConnectionResolver,
    InMemoryIdempotencyStore,
    InMemoryToolPermissions,
    ToolIdentity,
    ToolRegistry,
    ToolRequest,
    ToolRunner,
    ToolSpec,
)
from agentflow_tools.builtin import BuiltinDependencies, default_tool_registry
from agentflow_tools.netguard import HttpPolicy

ORG_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
ORG_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
EXECUTION = uuid.UUID("00000000-0000-0000-0000-0000000000e1")
ACTING_USER = uuid.UUID("00000000-0000-0000-0000-0000000000a1")  # owns the test connections


class EchoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str


class EchoOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    echoed: str


def echo_spec(name: str = "test.echo", **overrides: Any) -> ToolSpec:  # noqa: ANN401
    async def handler(ctx: object, data: BaseModel) -> BaseModel:
        assert isinstance(data, EchoInput)
        return EchoOutput(echoed=data.message)

    return ToolSpec(
        name=name,
        description="Echo a message",
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=handler,
        **overrides,
    )


def identity(
    org: uuid.UUID = ORG_A,
    *,
    authorized: frozenset[str] | None = None,
    execution_id: uuid.UUID | None = EXECUTION,
) -> ToolIdentity:
    return ToolIdentity(
        organization_id=org,
        actor="system",
        execution_id=execution_id,
        node_id="node-1",
        actor_user_id=ACTING_USER,
        authorized_tools=authorized,
    )


@dataclass
class Rig:
    registry: ToolRegistry
    permissions: InMemoryToolPermissions
    audit: InMemoryAuditSink
    idempotency: InMemoryIdempotencyStore
    runner: ToolRunner
    extra: dict[str, Any] = field(default_factory=dict)

    def request(
        self,
        tool: str,
        arguments: dict[str, Any],
        org: uuid.UUID = ORG_A,
        **kwargs: Any,  # noqa: ANN401
    ) -> ToolRequest:
        return ToolRequest(
            tool=tool,
            arguments=arguments,
            identity=kwargs.pop("identity", identity(org)),
            **kwargs,
        )


def make_rig(
    *specs: ToolSpec, granted: dict[uuid.UUID, set[str]] | None = None, **runner: Any
) -> Rig:  # noqa: ANN401
    registry = ToolRegistry()
    for spec in specs:
        registry.register(spec)
    registry.seal()
    permissions = InMemoryToolPermissions(
        granted if granted is not None else {ORG_A: {s.name for s in specs}}
    )
    audit = InMemoryAuditSink()
    idempotency = InMemoryIdempotencyStore()
    return Rig(
        registry,
        permissions,
        audit,
        idempotency,
        ToolRunner(registry, permissions, audit, idempotency=idempotency, **runner),
    )


class FakeResolver:
    """DNS stand-in. A value is one answer, or a list of answers consumed one per lookup."""

    def __init__(
        self,
        records: dict[str, list[str] | list[list[str]]],
        *,
        default: list[str] | None = None,
    ) -> None:
        self._records = records
        self._default = default
        self.lookups: dict[str, int] = {}

    async def __call__(self, host: str, port: int) -> list[str]:
        count = self.lookups.get(host, 0)
        self.lookups[host] = count + 1
        record = self._records.get(host, self._default)
        if record is None:
            raise OSError(f"no such host {host}")
        if record and isinstance(record[0], list):
            answers: list[list[str]] = record  # type: ignore[assignment]
            return answers[min(count, len(answers) - 1)]
        return record  # type: ignore[return-value]


def utc(year: int, month: int, day: int, hour: int = 0) -> datetime.datetime:
    return datetime.datetime(year, month, day, hour, tzinfo=datetime.UTC)


def builtin_rig(
    *,
    mail: Connector | None = None,
    calendar: Connector | None = None,
    llm: LLMProvider | None = None,
    granted: dict[uuid.UUID, set[str]] | None = None,
    http_policy: HttpPolicy | None = None,
) -> Rig:
    """All built-in tools, with a mail connection `mail-1` and a calendar connection `cal-1`."""
    tokens = TokenSet(
        "secret-access-token",
        "secret-refresh-token",
        datetime.datetime(2099, 1, 1, tzinfo=datetime.UTC),
    )
    resolver = InMemoryConnectionResolver()
    resolver.add(ORG_A, "mail-1", mail or MockMailConnector(), tokens, owner_user_id=ACTING_USER)
    resolver.add(
        ORG_A, "cal-1", calendar or MockCalendarConnector(), tokens, owner_user_id=ACTING_USER
    )
    provider = llm or MockProvider()
    registry = default_tool_registry(
        BuiltinDependencies(llm_provider=lambda: provider, http_policy=http_policy or HttpPolicy())
    )
    permissions = InMemoryToolPermissions(
        granted if granted is not None else {ORG_A: set(registry.names())}
    )
    audit = InMemoryAuditSink()
    idempotency = InMemoryIdempotencyStore()
    runner = ToolRunner(registry, permissions, audit, idempotency=idempotency, connections=resolver)
    return Rig(registry, permissions, audit, idempotency, runner, {"llm": provider})
