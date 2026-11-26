"""Validation issue/report format (ADR-007), published to the frontend via the JSON Schema.

Codes are stable constants: renaming or removing one is a breaking change for API clients.
"""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class IssueCode(StrEnum):
    MISSING_TRIGGER = "MISSING_TRIGGER"
    BROKEN_CONNECTION = "BROKEN_CONNECTION"
    UNREACHABLE_NODE = "UNREACHABLE_NODE"
    UNSUPPORTED_CYCLE = "UNSUPPORTED_CYCLE"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    INVALID_NODE_CONFIG = "INVALID_NODE_CONFIG"
    UNKNOWN_NODE_TYPE = "UNKNOWN_NODE_TYPE"
    INVALID_TRIGGER_CONFIG = "INVALID_TRIGGER_CONFIG"
    INCOMPATIBLE_EDGE_TYPES = "INCOMPATIBLE_EDGE_TYPES"
    UNFED_INPUT = "UNFED_INPUT"
    DUPLICATE_ID = "DUPLICATE_ID"
    INVALID_EDGE = "INVALID_EDGE"
    MISSING_CREDENTIALS = "MISSING_CREDENTIALS"
    MISSING_PERMISSION = "MISSING_PERMISSION"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    INVALID_TOOL_ARGUMENTS = "INVALID_TOOL_ARGUMENTS"
    MALFORMED_ENTRY = "MALFORMED_ENTRY"
    INVALID_TOOL_SCHEMA = "INVALID_TOOL_SCHEMA"
    PRIVATE_DATA_REACHES_EGRESS = "PRIVATE_DATA_REACHES_EGRESS"  # ADR-031
    AGENT_PRIVATE_AND_EGRESS_TOOLS = "AGENT_PRIVATE_AND_EGRESS_TOOLS"  # ADR-031
    # ADR-019: node catalog and References
    UNKNOWN_REFERENCE_ROOT = "UNKNOWN_REFERENCE_ROOT"
    REFERENCE_UNKNOWN_NODE = "REFERENCE_UNKNOWN_NODE"
    REFERENCE_UNKNOWN_PORT = "REFERENCE_UNKNOWN_PORT"
    REFERENCE_FORWARD = "REFERENCE_FORWARD"
    REFERENCE_NOT_PURE = "REFERENCE_NOT_PURE"
    REFERENCE_TOO_DEEP = "REFERENCE_TOO_DEEP"
    REFERENCE_TYPE_MISMATCH = "REFERENCE_TYPE_MISMATCH"
    REFERENCE_LIMIT_EXCEEDED = "REFERENCE_LIMIT_EXCEEDED"
    ITEM_OUTSIDE_FOR_EACH = "ITEM_OUTSIDE_FOR_EACH"
    MULTIPLE_OUTPUT_NODES = "MULTIPLE_OUTPUT_NODES"
    OUTPUT_NODE_HAS_SUCCESSOR = "OUTPUT_NODE_HAS_SUCCESSOR"
    OUTPUT_UNFED = "OUTPUT_UNFED"
    UNKNOWN_AGENT_VERSION = "UNKNOWN_AGENT_VERSION"
    AGENT_VERSION_NOT_VISIBLE = "AGENT_VERSION_NOT_VISIBLE"
    DEPRECATED_NODE = "DEPRECATED_NODE"


class ValidationIssue(_Model):
    code: IssueCode
    severity: Severity
    message: Annotated[str, Field(min_length=1)]
    node_id: str | None = None
    edge_id: str | None = None
    suggested_resolution: Annotated[str, Field(min_length=1)]


class ValidationReport(_Model):
    valid: bool
    error_count: Annotated[int, Field(ge=0)]
    warning_count: Annotated[int, Field(ge=0)]
    issues: tuple[ValidationIssue, ...]
