"""The only node types the generator may emit: the ADR-005 catalogue plus the ADR-019/024 types
the assistant can fill safely (ADR-034), nothing else. ``control.for_each`` is deliberately absent:
its nested body graph is not proposed by the model (ADR-034 "Known limitations").

Model output is untrusted, so the allow-list lives here in code, never in the prompt.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from workflow_schema.models import (
    AgentRunConfig,
    BranchConditionConfig,
    HttpActionConfig,
    HumanApprovalConfig,
    JoinConfig,
    LlmAgentConfig,
    ManualTriggerConfig,
    NodeCategory,
    OutputConfig,
    ScheduleTriggerConfig,
    ToolActionConfig,
    TransformActionConfig,
    WebhookTriggerConfig,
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
    "trigger.webhook",
    "agent.run",
    "control.join",
    "output",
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
    "trigger.webhook": NodeSpec(
        NodeCategory.TRIGGER,
        WebhookTriggerConfig,
        "Starts the workflow when an HTTP webhook is received; its config is always empty.",
    ),
    "agent.run": NodeSpec(
        NodeCategory.AGENT,
        AgentRunConfig,
        "Runs a published Agent: config.agent_version_id must be a version id from the "
        "published_agents data block; config.inputs maps input names to literals or References "
        "{{ nodes.<id>.output.payload }}. Never set evaluator.",
    ),
    "control.join": NodeSpec(
        NodeCategory.CONTROL,
        JoinConfig,
        "Waits for several incoming paths: policy all, any (first path) or optional.",
    ),
    "output": NodeSpec(
        NodeCategory.OUTPUT,
        OutputConfig,
        "Names the workflow result; it takes the data of its one incoming edge. Config empty.",
    ),
}

# Node types that need data the organization must provide before the model may use them.
REQUIRES_PUBLISHED_AGENT = "agent.run"
REQUIRES_GRANTED_TOOL = "action.tool"

# Granted tools that make an integration supported (ADR-033: Gmail through ``mailbox.read``).
# The unsupported-integration backstop stays quiet about these when the tool is granted.
TOOL_INTEGRATIONS: dict[str, tuple[str, ...]] = {
    "mailbox.read": ("gmail", "email"),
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
