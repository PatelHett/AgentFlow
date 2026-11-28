"""Individual validation rules. Each rule is a pure function returning issues."""

from collections import Counter
from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ValidationError

from workflow_schema.models import (
    AgentRunConfig,
    BranchConditionConfig,
    ForEachConfig,
    HttpActionConfig,
    HumanApprovalConfig,
    JoinConfig,
    LlmAgentConfig,
    ManualTriggerConfig,
    OutputConfig,
    ScheduleTriggerConfig,
    ToolActionConfig,
    TransformActionConfig,
    WebhookTriggerConfig,
)
from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.context import ToolInfo, ValidationContext
from workflow_validation.cron import is_valid_cron, is_valid_timezone, never_fires

CONFIG_MODELS: dict[str, type[BaseModel]] = {
    "trigger.manual": ManualTriggerConfig,
    "trigger.schedule": ScheduleTriggerConfig,
    "trigger.webhook": WebhookTriggerConfig,
    "action.http": HttpActionConfig,
    "action.tool": ToolActionConfig,
    "action.transform": TransformActionConfig,
    "approval.human": HumanApprovalConfig,
    "condition.branch": BranchConditionConfig,
    "agent.llm": LlmAgentConfig,
    "agent.run": AgentRunConfig,
    "control.join": JoinConfig,
    "control.for_each": ForEachConfig,
    "output": OutputConfig,
}

# ADR-024: limits that have their own issue code (reported by the control-flow rules), so the
# generic config error for the same field is not repeated.
_SPECIFIC_CODE_FIELDS = {
    "control.join": {"policy"},
    "control.for_each": {"max_items", "concurrency"},
}


def _issue(
    code: IssueCode,
    severity: Severity,
    message: str,
    suggested_resolution: str,
    node_id: str | None = None,
    edge_id: str | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        severity=severity,
        message=message,
        node_id=node_id,
        edge_id=edge_id,
        suggested_resolution=suggested_resolution,
    )


def _nodes(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = definition.get("nodes")
    if not isinstance(raw, list):
        return []
    return [n for n in raw if isinstance(n, Mapping)]


def _edges(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = definition.get("edges")
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, Mapping)]


def _node_ids(definition: Mapping[str, Any]) -> set[str]:
    return {n["id"] for n in _nodes(definition) if isinstance(n.get("id"), str)}


def _is_registered_trigger(node: Mapping[str, Any]) -> bool:
    node_type = node.get("type")
    return (
        isinstance(node_type, str)
        and node_type in CONFIG_MODELS
        and node_type.startswith("trigger.")
    )


def check_structure(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    """Entries the other rules cannot interpret are reported here instead of being dropped."""
    issues: list[ValidationIssue] = []
    for key, required in (("nodes", ("id",)), ("edges", ("id", "source", "target"))):
        raw = definition.get(key)
        if not isinstance(raw, list):
            issues.append(
                _issue(
                    IssueCode.MALFORMED_ENTRY,
                    Severity.ERROR,
                    f"{key!r} must be a list, got {type(raw).__name__}.",
                    f"Provide {key!r} as a list of objects.",
                )
            )
            continue
        for index, entry in enumerate(raw):
            if not isinstance(entry, Mapping):
                issues.append(
                    _issue(
                        IssueCode.MALFORMED_ENTRY,
                        Severity.ERROR,
                        f"{key}[{index}] must be an object, got {type(entry).__name__}.",
                        f"Replace {key}[{index}] with an object or remove it.",
                    )
                )
                continue
            for field in required:
                if not isinstance(entry.get(field), str) or not entry.get(field):
                    ident = entry.get("id") if isinstance(entry.get("id"), str) else None
                    issues.append(
                        _issue(
                            IssueCode.MISSING_REQUIRED_FIELD,
                            Severity.ERROR,
                            f"{key}[{index}] is missing required field {field!r}.",
                            f"Provide a non-empty string {field!r}.",
                            node_id=ident if key == "nodes" else None,
                            edge_id=ident if key == "edges" else None,
                        )
                    )
    return issues


def check_trigger_present(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    if any(_is_registered_trigger(n) for n in _nodes(definition)):
        return []
    return [
        _issue(
            IssueCode.MISSING_TRIGGER,
            Severity.ERROR,
            "Workflow has no trigger node, so nothing can start it.",
            "Add a trigger node such as trigger.manual or trigger.schedule.",
        )
    ]


def check_connections(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    known = _node_ids(definition)
    issues: list[ValidationIssue] = []
    for edge in _edges(definition):
        for end in ("source", "target"):
            endpoint = edge.get(end)
            if isinstance(endpoint, str) and endpoint not in known:
                issues.append(
                    _issue(
                        IssueCode.BROKEN_CONNECTION,
                        Severity.ERROR,
                        f"Edge {edge.get('id')!r} {end} references unknown node {endpoint!r}.",
                        "Reconnect the edge to an existing node or delete it.",
                        node_id=endpoint,
                        edge_id=str(edge.get("id")),
                    )
                )
    return issues


def _successors(definition: Mapping[str, Any]) -> dict[str, list[str]]:
    known = _node_ids(definition)
    successors: dict[str, list[str]] = {node_id: [] for node_id in known}
    for edge in _edges(definition):
        source, target = edge.get("source"), edge.get("target")
        if (
            isinstance(source, str)
            and isinstance(target, str)
            and source in known
            and target in known
        ):
            successors[source].append(target)
    return successors


def check_reachability(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    triggers = [
        n["id"]
        for n in _nodes(definition)
        if isinstance(n.get("id"), str) and _is_registered_trigger(n)
    ]
    if not triggers:
        return []  # MISSING_TRIGGER already explains why nothing is reachable
    successors = _successors(definition)
    seen: set[str] = set()
    stack = list(triggers)
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(successors[current])
    return [
        _issue(
            IssueCode.UNREACHABLE_NODE,
            Severity.ERROR,
            f"Node {node_id!r} cannot be reached from any trigger.",
            "Connect the node to the flow starting at a trigger, or remove it.",
            node_id=node_id,
        )
        for node_id in sorted(_node_ids(definition) - seen)
    ]


def _strongly_connected_components(successors: dict[str, list[str]]) -> list[list[str]]:
    """Iterative Tarjan over nodes visited in sorted order (deterministic, no recursion limit)."""
    index_of: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0
    for root in sorted(successors):
        if root in index_of:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node_id, child_pos = work.pop()
            if child_pos == 0:
                index_of[node_id] = low[node_id] = counter
                counter += 1
                stack.append(node_id)
                on_stack.add(node_id)
            children = sorted(successors[node_id])
            descended = False
            for pos in range(child_pos, len(children)):
                child = children[pos]
                if child not in index_of:
                    work.append((node_id, pos + 1))
                    work.append((child, 0))
                    descended = True
                    break
                if child in on_stack:
                    low[node_id] = min(low[node_id], index_of[child])
            if descended:
                continue
            if low[node_id] == index_of[node_id]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node_id:
                        break
                components.append(sorted(component))
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node_id])
    return components


def check_cycles(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    successors = _successors(definition)
    issues: list[ValidationIssue] = []
    for component in sorted(_strongly_connected_components(successors)):
        first = component[0]
        if len(component) == 1 and first not in successors[first]:
            continue
        issues.append(
            _issue(
                IssueCode.UNSUPPORTED_CYCLE,
                Severity.ERROR,
                f"Nodes {component} form a cycle; loops are not supported.",
                "Remove an edge so the flow only moves forward.",
                node_id=first,
            )
        )
    return issues


def _str_id(node: Mapping[str, Any]) -> str | None:
    node_id = node.get("id")
    return node_id if isinstance(node_id, str) else None


NODE_KEYS = {"id", "type", "category", "config", "inputs", "outputs", "metadata", "execution"}
CATEGORY_OF = {t: t.split(".")[0] for t in CONFIG_MODELS}
CATEGORY_OF["approval.human"] = "action"
CATEGORY_OF["output"] = "output"


def _check_node_shape(
    node: Mapping[str, Any], node_type: str, node_id: str | None
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if node.get("category") != CATEGORY_OF[node_type]:
        issues.append(
            _issue(
                IssueCode.INVALID_NODE_CONFIG,
                Severity.ERROR,
                f"Node {node_id!r} of type {node_type!r} must have category "
                f"{CATEGORY_OF[node_type]!r}, got {node.get('category')!r}.",
                f"Set category to {CATEGORY_OF[node_type]!r}.",
                node_id=node_id,
            )
        )
    for key in sorted(set(node) - NODE_KEYS):
        issues.append(
            _issue(
                IssueCode.INVALID_NODE_CONFIG,
                Severity.ERROR,
                f"Node {node_id!r} has unknown field {key!r}.",
                f"Remove {key!r}; nodes only support {', '.join(sorted(NODE_KEYS))}.",
                node_id=node_id,
            )
        )
    return issues


def check_node_configs(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for node in _nodes(definition):
        node_id = _str_id(node)
        node_type = node.get("type")
        if node_type not in CONFIG_MODELS:
            issues.append(
                _issue(
                    IssueCode.UNKNOWN_NODE_TYPE,
                    Severity.ERROR,
                    f"Node {node_id!r} has unknown type {node_type!r}.",
                    "Use one of the supported node types: " + ", ".join(sorted(CONFIG_MODELS)),
                    node_id=node_id,
                )
            )
            continue
        issues.extend(_check_node_shape(node, str(node_type), node_id))
        config = node.get("config")
        if config is None:
            issues.append(
                _issue(
                    IssueCode.MISSING_REQUIRED_FIELD,
                    Severity.ERROR,
                    f"Node {node_id!r} is missing required field config.",
                    "Add a config object for the node.",
                    node_id=node_id,
                )
            )
            continue
        try:
            CONFIG_MODELS[node_type].model_validate(config)
        except ValidationError as exc:
            specific = _SPECIFIC_CODE_FIELDS.get(str(node_type), set())
            for error in exc.errors():
                if error["loc"] and error["loc"][0] in specific:
                    continue
                path = ".".join(["config", *(str(part) for part in error["loc"])])
                missing = error["type"] == "missing"
                issues.append(
                    _issue(
                        IssueCode.MISSING_REQUIRED_FIELD
                        if missing
                        else IssueCode.INVALID_NODE_CONFIG,
                        Severity.ERROR,
                        f"Node {node_id!r} {path}: {error['msg']}.",
                        f"Provide a value for {path}."
                        if missing
                        else f"Fix {path} to match the {node_type} schema.",
                        node_id=node_id,
                    )
                )
    return issues


def check_trigger_configs(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for node in _nodes(definition):
        config = node.get("config")
        if node.get("type") != "trigger.schedule" or not isinstance(config, Mapping):
            continue
        cron, timezone = config.get("cron"), config.get("timezone", "UTC")
        if isinstance(cron, str) and cron and not is_valid_cron(cron):
            issues.append(
                _issue(
                    IssueCode.INVALID_TRIGGER_CONFIG,
                    Severity.ERROR,
                    f"Schedule trigger {_str_id(node)!r} has an invalid cron expression {cron!r}.",
                    "Use five fields (minute hour day-of-month month day-of-week), "
                    "e.g. '0 9 * * 1-5'.",
                    node_id=_str_id(node),
                )
            )
        elif isinstance(cron, str) and never_fires(cron):
            issues.append(
                _issue(
                    IssueCode.INVALID_TRIGGER_CONFIG,
                    Severity.WARNING,
                    f"Schedule trigger {_str_id(node)!r} cron {cron!r} names a date that never "
                    "occurs, so it will never fire.",
                    "Pick a day-of-month that exists in the selected months.",
                    node_id=_str_id(node),
                )
            )
        if isinstance(timezone, str) and timezone and not is_valid_timezone(timezone):
            issues.append(
                _issue(
                    IssueCode.INVALID_TRIGGER_CONFIG,
                    Severity.ERROR,
                    f"Schedule trigger {_str_id(node)!r} has unknown timezone {timezone!r}.",
                    "Use an IANA timezone name such as 'UTC' or 'Europe/Berlin'.",
                    node_id=_str_id(node),
                )
            )
    return issues


def _ports(node: Mapping[str, Any], key: str) -> dict[str, str]:
    """Port name -> data type for well-formed ports; malformed entries are ignored."""
    raw = node.get(key)
    if not isinstance(raw, list):
        return {}
    return {
        p["name"]: p["type"]
        for p in raw
        if isinstance(p, Mapping)
        and isinstance(p.get("name"), str)
        and isinstance(p.get("type"), str)
    }


def _required_inputs(node: Mapping[str, Any]) -> set[str]:
    raw = node.get("inputs")
    if not isinstance(raw, list):
        return set()
    return {
        p["name"]
        for p in raw
        if isinstance(p, Mapping) and isinstance(p.get("name"), str) and p.get("required", True)
    }


def _types_compatible(produced: str, expected: str) -> bool:
    return (
        produced == expected
        or "any" in (produced, expected)
        or (produced == "integer" and expected == "number")
    )


def check_edge_types(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    """Match ports by name along each edge; a target input is fed if any incoming edge matches."""
    # Ambiguous (duplicate) ids are reported by DUPLICATE_ID; their ports are not compared, so
    # the result never depends on which duplicate comes last in the array.
    counts = Counter(n["id"] for n in _nodes(definition) if isinstance(n.get("id"), str))
    ambiguous = {i for i, count in counts.items() if count > 1}
    by_id = {
        n["id"]: n
        for n in _nodes(definition)
        if isinstance(n.get("id"), str) and n["id"] not in ambiguous
    }
    issues: list[ValidationIssue] = []
    fed: dict[str, set[str]] = {}
    for edge in _edges(definition):
        source, target = by_id.get(edge.get("source")), by_id.get(edge.get("target"))
        if source is None or target is None:
            continue
        outputs, inputs = _ports(source, "outputs"), _ports(target, "inputs")
        # `payload` is the whole upstream data: any incoming edge feeds it (ADR-019 presets
        # declare named output ports, e.g. `messages`, instead of the uniform `payload`)
        fed.setdefault(target["id"], set()).update({*outputs, "payload"})
        for name, expected in sorted(inputs.items()):
            produced = outputs.get(name)
            if produced is not None and not _types_compatible(produced, expected):
                issues.append(
                    _issue(
                        IssueCode.INCOMPATIBLE_EDGE_TYPES,
                        Severity.ERROR,
                        f"Edge {edge.get('id')!r}: {source['id']!r} outputs {name!r} as "
                        f"{produced} but {target['id']!r} expects {expected}.",
                        "Change one of the port types or insert a transform node between them.",
                        node_id=target["id"],
                        edge_id=str(edge.get("id")),
                    )
                )
    for node_id, provided in sorted(fed.items()):
        for name in sorted(_required_inputs(by_id[node_id]) - provided):
            issues.append(
                _issue(
                    IssueCode.UNFED_INPUT,
                    Severity.WARNING,
                    f"Required input {name!r} of node {node_id!r} is not provided by any "
                    "incoming edge.",
                    f"Connect a node that outputs {name!r}, or mark the input as not required.",
                    node_id=node_id,
                )
            )
    return issues


# Permission a connection must grant for a node type that can reference one.
REQUIRED_PERMISSION = {"action.http": "http.request", "agent.llm": "llm.invoke"}


def check_integrations(
    definition: Mapping[str, Any], context: ValidationContext
) -> list[ValidationIssue]:
    connections = {c.id: c for c in context.connections}
    issues: list[ValidationIssue] = []
    for node in _nodes(definition):
        config, node_type = node.get("config"), node.get("type")
        if not isinstance(config, Mapping) or node_type not in REQUIRED_PERMISSION:
            continue
        providers = context.node_connection_providers.get(str(node_type), ())
        connection_id = config.get("connection_id")
        node_id = _str_id(node)
        if not isinstance(connection_id, str):
            if providers:
                issues.append(
                    _issue(
                        IssueCode.MISSING_CREDENTIALS,
                        Severity.ERROR,
                        f"Node {node_id!r} of type {node_type!r} needs a connection "
                        f"({', '.join(providers)}), but none is selected.",
                        "Connect the integration in settings and select it on the node.",
                        node_id=node_id,
                    )
                )
            continue
        connection = connections.get(connection_id)
        if connection is None:
            issues.append(
                _issue(
                    IssueCode.MISSING_CREDENTIALS,
                    Severity.ERROR,
                    f"Node {node_id!r} references connection {connection_id!r}, which is not "
                    "available.",
                    "Connect the integration in settings, or select another connection.",
                    node_id=node_id,
                )
            )
            continue
        if providers and connection.provider not in providers:
            issues.append(
                _issue(
                    IssueCode.MISSING_CREDENTIALS,
                    Severity.ERROR,
                    f"Connection {connection_id!r} used by node {node_id!r} is a "
                    f"{connection.provider!r} connection; this node needs one of: "
                    f"{', '.join(providers)}.",
                    "Select a connection from a supported provider.",
                    node_id=node_id,
                )
            )
            continue
        permission = REQUIRED_PERMISSION[str(node_type)]
        if permission not in connection.permissions:
            issues.append(
                _issue(
                    IssueCode.MISSING_PERMISSION,
                    Severity.ERROR,
                    f"Connection {connection_id!r} used by node {node_id!r} does not grant "
                    f"permission {permission!r}.",
                    f"Grant {permission!r} to the connection or use a connection that has it.",
                    node_id=node_id,
                )
            )
    return issues


def _is_expression(value: Any) -> bool:  # noqa: ANN401
    return isinstance(value, Mapping) and set(value) == {"expr"} and isinstance(value["expr"], str)


def contains_reference(value: Any) -> bool:  # noqa: ANN401
    """Whether any string inside ``value`` (recursively) holds a ``{{`` Reference (ADR-019).
    ``{"expr": ...}`` values are the Expression language and never count."""
    if isinstance(value, str):
        return "{{" in value
    if isinstance(value, Mapping):
        return set(value) != {"expr"} and any(contains_reference(v) for v in value.values())
    if isinstance(value, list | tuple):
        return any(contains_reference(v) for v in value)
    return False


def _argument_errors(tool: ToolInfo, arguments: Mapping[str, Any]) -> list[str]:
    """Schema violations of the literal arguments, described without echoing any value.
    Expression and Reference arguments are resolved at run time, so they count as present and
    are not checked."""
    literal = {
        k: v for k, v in arguments.items() if not (_is_expression(v) or contains_reference(v))
    }
    dynamic = set(arguments) - set(literal)
    schema = dict(tool.input_schema)
    schema["required"] = [r for r in schema.get("required", []) if r not in dynamic]
    problems: list[str] = []
    for error in Draft202012Validator(schema).iter_errors(literal):
        where = ".".join(str(p) for p in error.absolute_path) or "arguments"
        if error.validator == "required" and isinstance(error.instance, Mapping):
            missing = sorted(set(error.validator_value) - set(error.instance))
            problems.append(f"missing required argument(s): {', '.join(missing)}")
        elif error.validator == "additionalProperties" and isinstance(error.instance, Mapping):
            known = set(schema.get("properties", {}))
            problems.append(
                f"unknown argument(s): {', '.join(sorted(set(error.instance) - known))}"
            )
        else:
            problems.append(f"{where} violates {error.validator!r}")
    return sorted(set(problems))


def tool_argument_errors(tool: ToolInfo, arguments: Mapping[str, Any]) -> list[str]:
    """Public name of the argument check (ADR-034: the generator and field fill use it too)."""
    return _argument_errors(tool, arguments)


def check_tool_nodes(
    definition: Mapping[str, Any], context: ValidationContext
) -> list[ValidationIssue]:
    """ADR-012: `action.tool` nodes must name a registered, granted tool with valid arguments
    and, where the tool needs one, a usable connection of the right kind."""
    tools = {t.name: t for t in context.tools}
    connections = {c.id: c for c in context.connections}
    issues: list[ValidationIssue] = []
    for node in _nodes(definition):
        config = node.get("config")
        if node.get("type") != "action.tool" or not isinstance(config, Mapping):
            continue
        node_id, name = _str_id(node), config.get("tool")
        if not isinstance(name, str):
            continue  # reported by the node config rule
        tool = tools.get(name)
        if tool is None:
            issues.append(
                _issue(
                    IssueCode.UNKNOWN_TOOL,
                    Severity.ERROR,
                    f"Node {node_id!r} uses tool {name!r}, which is not registered.",
                    "Pick one of the registered tools; tools cannot be defined in a workflow.",
                    node_id=node_id,
                )
            )
            continue
        if not tool.granted:
            issues.append(
                _issue(
                    IssueCode.MISSING_PERMISSION,
                    Severity.ERROR,
                    f"Tool {name!r} used by node {node_id!r} is not enabled for this organization.",
                    "Ask an organization admin to enable the tool, or use another tool.",
                    node_id=node_id,
                )
            )
        schema_ok = True
        try:
            Draft202012Validator.check_schema(tool.input_schema)
        except SchemaError:
            schema_ok = False
            issues.append(
                _issue(
                    IssueCode.INVALID_TOOL_SCHEMA,
                    Severity.ERROR,
                    f"Tool {name!r} used by node {node_id!r} has an invalid input schema in the "
                    "registry, so its arguments cannot be checked.",
                    "Report this to the platform team; the tool registration must be fixed.",
                    node_id=node_id,
                )
            )
        arguments = config.get("arguments")
        for problem in (
            _argument_errors(tool, arguments if isinstance(arguments, Mapping) else {})
            if schema_ok
            else []
        ):
            issues.append(
                _issue(
                    IssueCode.INVALID_TOOL_ARGUMENTS,
                    Severity.ERROR,
                    f"Node {node_id!r} arguments for tool {name!r}: {problem}.",
                    f"Fix the arguments to match the input schema of {name!r}.",
                    node_id=node_id,
                )
            )
        if tool.connection_providers:
            connection_id = config.get("connection_id")
            connection = connections.get(connection_id) if isinstance(connection_id, str) else None
            if connection is None or connection.provider not in tool.connection_providers:
                issues.append(
                    _issue(
                        IssueCode.MISSING_CREDENTIALS,
                        Severity.ERROR,
                        f"Tool {name!r} used by node {node_id!r} needs a connection "
                        f"({', '.join(tool.connection_providers)}) that is available.",
                        "Connect the integration in settings and select it on the node.",
                        node_id=node_id,
                    )
                )
    return issues


def check_duplicate_ids(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    seen_nodes: set[str] = set()
    for node in _nodes(definition):
        node_id = _str_id(node)
        if node_id is None:
            continue
        if node_id in seen_nodes:
            issues.append(
                _issue(
                    IssueCode.DUPLICATE_ID,
                    Severity.ERROR,
                    f"Node id {node_id!r} is used more than once.",
                    "Give every node a unique id.",
                    node_id=node_id,
                )
            )
        seen_nodes.add(node_id)
    seen_edges: set[str] = set()
    for edge in _edges(definition):
        edge_id = edge.get("id")
        if not isinstance(edge_id, str):
            continue
        if edge_id in seen_edges:
            issues.append(
                _issue(
                    IssueCode.DUPLICATE_ID,
                    Severity.ERROR,
                    f"Edge id {edge_id!r} is used more than once.",
                    "Give every edge a unique id.",
                    edge_id=edge_id,
                )
            )
        seen_edges.add(edge_id)
    return issues


def check_edge_semantics(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    types = {n["id"]: n.get("type") for n in _nodes(definition) if isinstance(n.get("id"), str)}
    cases_branches = {
        n["id"]
        for n in _nodes(definition)
        if isinstance(n.get("id"), str)
        and n.get("type") == "condition.branch"
        and isinstance(n.get("config"), Mapping)
        and "cases" in n["config"]
    }
    issues: list[ValidationIssue] = []
    for edge in _edges(definition):
        edge_id = str(edge.get("id"))
        target, source, handle = edge.get("target"), edge.get("source"), edge.get("source_handle")
        if isinstance(target, str) and str(types.get(target, "")).startswith("trigger."):
            issues.append(
                _issue(
                    IssueCode.INVALID_EDGE,
                    Severity.ERROR,
                    f"Edge {edge_id!r} points into trigger {target!r}; triggers have no inputs.",
                    "Remove the edge or connect it to a non-trigger node.",
                    node_id=target,
                    edge_id=edge_id,
                )
            )
        if handle is None or not isinstance(source, str) or source not in types:
            continue
        if source in cases_branches:
            continue  # handles of a cases Branch are checked by the control-flow rules
        if types[source] != "condition.branch" or handle not in ("true", "false"):
            issues.append(
                _issue(
                    IssueCode.INVALID_EDGE,
                    Severity.ERROR,
                    f"Edge {edge_id!r} uses source handle {handle!r}, which node {source!r} "
                    "does not provide.",
                    "Only condition.branch nodes have handles, and they are 'true' and 'false'.",
                    node_id=source,
                    edge_id=edge_id,
                )
            )
    return issues
