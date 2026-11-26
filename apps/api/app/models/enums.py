from enum import StrEnum

# One definition for the API and the worker (scheduled runs are admitted by the worker).
from agentflow_execution.quota import PlanKey as PlanKey


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


def sql_in(values: type[StrEnum] | tuple[str, ...]) -> str:
    """Render ('a', 'b') for CHECK constraints from an enum or tuple."""
    items = [m.value for m in values] if isinstance(values, type) else list(values)
    return "(" + ", ".join(f"'{v}'" for v in items) + ")"


class ExecutionStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StepStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class EventLevel(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class TriggerType(StrEnum):
    MANUAL = "manual"
    SCHEDULE = "schedule"
    EVENT = "event"
    PLAYGROUND = "playground"  # ADR-020: an Agent Draft run from the Playground, no Workflow
    WEBHOOK = "webhook"


class MissedPolicy(StrEnum):
    SKIP = "skip"
    RUN_ONE = "run_one"
    CATCH_UP = "catch_up"


class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    ERROR = "error"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ActorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    AGENT = "agent"


class IntegrationProvider(StrEnum):
    GMAIL = "gmail"


class LLMProviderType(StrEnum):
    """Kinds of LLM provider an organization can configure (ADR-023)."""

    OPENAI_COMPATIBLE = "openai_compatible"
    OPENAI = "openai"
    OLLAMA = "ollama"
    MOCK = "mock"
