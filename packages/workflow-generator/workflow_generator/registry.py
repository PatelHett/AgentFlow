"""The only node types the generator may emit: the ADR-005 catalogue, nothing else.

Model output is untrusted, so the allow-list lives here in code, never in the prompt.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from workflow_schema.models import (
    BranchConditionConfig,
    HttpActionConfig,
    HumanApprovalConfig,
    LlmAgentConfig,
    ManualTriggerConfig,
    NodeCategory,
    ScheduleTriggerConfig,
    ToolActionConfig,
    TransformActionConfig,
)

NodeTypeName = Literal[
    "trigger.manual",
    "trigger.schedule",
    "action.http",
    "action.tool",
    "action.transform",
    "approval.human",
    "condition.branch",
    "agent.llm",
]


@dataclass(frozen=True)
class NodeSpec:
    category: NodeCategory
    config_model: type[BaseModel]
    purpose: str


NODE_SPECS: dict[str, NodeSpec] = {
    "trigger.manual": NodeSpec(
        NodeCategory.TRIGGER, ManualTriggerConfig, "Starts the workflow when a user runs it."
    ),
    "trigger.schedule": NodeSpec(
        NodeCategory.TRIGGER,
        ScheduleTriggerConfig,
        "Starts the workflow on a five-field cron schedule.",
    ),
    "action.http": NodeSpec(
        NodeCategory.ACTION, HttpActionConfig, "Calls an HTTP endpoint (GET/POST/PUT/PATCH/DELETE)."
    ),
    "action.tool": NodeSpec(
        NodeCategory.ACTION,
        ToolActionConfig,
        "Runs one registered tool: config.tool names it, config.arguments are its arguments.",
    ),
    "action.transform": NodeSpec(
        NodeCategory.ACTION, TransformActionConfig, "Reshapes data with an expression."
    ),
    "approval.human": NodeSpec(
        NodeCategory.ACTION, HumanApprovalConfig, "Pauses until a person approves or rejects."
    ),
    "condition.branch": NodeSpec(
        NodeCategory.CONDITION,
        BranchConditionConfig,
        "Branches on a boolean expression; outgoing edges use source_handle 'true' or 'false'.",
    ),
    "agent.llm": NodeSpec(
        NodeCategory.AGENT,
        LlmAgentConfig,
        "Asks a language model to do a task described by a prompt.",
    ),
}

# Integrations the platform has no node type for (yet). Matching is deliberately conservative
# and deterministic: it backs up the model's own warnings, it never adds nodes.
UNSUPPORTED_INTEGRATIONS: dict[str, tuple[str, ...]] = {
    "gmail": ("gmail",),
    "email": ("email", "e-mail", "inbox", "imap", "smtp"),
    "slack": ("slack",),
    "google sheets": ("google sheets", "spreadsheet"),
    "salesforce": ("salesforce",),
    "twilio sms": ("sms", "twilio", "text message"),
    "database": ("sql database", "postgres", "mysql", "mongodb"),
    "file system": ("local file", "file system", "ftp"),
}
