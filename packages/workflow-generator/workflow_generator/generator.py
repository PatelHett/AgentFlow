import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from agentflow_llm import LLMProvider, LLMRequest, LLMStructuredOutputError
from workflow_generator.assemble import all_nodes, assemble_graph
from workflow_generator.errors import InvalidDescriptionError, InvalidModelOutputError
from workflow_generator.prompt import build_messages
from workflow_generator.registry import TOOL_INTEGRATIONS, UNSUPPORTED_INTEGRATIONS
from workflow_generator.revision import keep_unchanged_ids
from workflow_generator.rules import CONNECTION_WARNING, Allowances, needed_connection
from workflow_generator.schemas import (
    MAX_HISTORY_TURNS,
    ChatTurn,
    GenerationWarning,
    ModelOutput,
    NodeExplanation,
    PublishedAgent,
    WorkflowProposal,
)
from workflow_validation import ValidationContext, validate

MAX_DESCRIPTION_CHARS = 4000
MAX_COMPLETION_TOKENS = 4096  # a proposal is at most 30 small nodes


class WorkflowGenerator:
    """Description in, proposal out. Holds only an LLM provider: it has no executor, no database
    and no credentials, so generating can never run, save or authorize anything."""

    def __init__(
        self,
        provider: LLMProvider,
        context: ValidationContext | None = None,
        *,
        agents: Sequence[PublishedAgent] = (),
    ) -> None:
        self._provider = provider
        self._context = context or ValidationContext()
        self._agents = tuple(agents)
        self._allow = Allowances.build(self._context, self._agents)

    async def generate(
        self,
        description: str,
        *,
        history: Sequence[ChatTurn] = (),
        current_graph: Mapping[str, Any] | None = None,
    ) -> WorkflowProposal:
        """ADR-034: with ``history`` and ``current_graph`` the proposal is a revision of the
        canvas. Both are untrusted data; neither can widen what the proposal may contain."""
        text = description.strip()
        if not text:
            raise InvalidDescriptionError("description is empty")
        if len(text) > MAX_DESCRIPTION_CHARS:
            raise InvalidDescriptionError(f"description exceeds {MAX_DESCRIPTION_CHARS} characters")
        if len(history) > MAX_HISTORY_TURNS:
            raise InvalidDescriptionError(f"history exceeds {MAX_HISTORY_TURNS} turns")

        tools = self._allow.granted_tools()
        request = LLMRequest(
            messages=build_messages(
                text,
                tools,
                agents=self._agents,
                history=history,
                current_graph=current_graph,
            ),
            temperature=0,
            max_tokens=MAX_COMPLETION_TOKENS,
        )
        try:
            output = (await self._provider.complete_structured(request, ModelOutput)).data
        except (LLMStructuredOutputError, ValidationError) as exc:
            raise InvalidModelOutputError(
                "model output does not match the proposal schema"
            ) from exc

        output = keep_unchanged_ids(output, current_graph)
        graph = assemble_graph(output, self._allow, current_graph)
        warnings = _with_unsupported_integrations(
            text, list(output.warnings), frozenset(t.name for t in tools)
        )
        warnings.extend(_connection_warnings(graph, self._allow))
        return WorkflowProposal(
            graph=graph,
            explanations=[
                NodeExplanation(node_id=n["id"], explanation=n["metadata"]["description"])
                for n in all_nodes(graph)
            ],
            warnings=warnings,
            clarification_questions=list(output.clarification_questions),
            validation=validate(graph, self._context),
            reply=_reply(output),
        )


def _reply(output: ModelOutput) -> str:
    """The model's chat line, or a plain one written here when it gave none."""
    if output.reply.strip():
        return output.reply.strip()
    if not output.nodes and output.clarification_questions:
        return output.clarification_questions[0]
    if not output.nodes:
        return "I could not build a workflow from that; please describe it in more detail."
    return f"Here is a proposal with {len(output.nodes)} steps. Review it, then apply it."


def _connection_warnings(graph: Mapping[str, Any], allow: Allowances) -> list[GenerationWarning]:
    """``connection_id`` is never chosen by the model: the person picks one in the editor."""
    warnings: list[GenerationWarning] = []
    for node in all_nodes(graph):
        tool = needed_connection(node["type"], node["config"], allow)
        if tool is not None:
            warnings.append(
                GenerationWarning(
                    kind="assumption",
                    message=f"Node {node['id']!r} uses {tool}: {CONNECTION_WARNING} for it in "
                    "the node settings before running the workflow.",
                )
            )
    return warnings


def _mentions(text: str, keyword: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text) is not None


def _with_unsupported_integrations(
    description: str, warnings: list[GenerationWarning], granted_tools: Collection[str] = ()
) -> list[GenerationWarning]:
    """Deterministic backstop: warn about known-unsupported integrations the model did not.

    Whole-word matching only, and an integration the organization has a granted tool namespace
    for (``email.search`` covers "email") or a granted tool listed in ``TOOL_INTEGRATIONS``
    (``mailbox.read`` covers Gmail, ADR-033) is not unsupported."""
    lowered = description.lower()
    offered = {tool.split(".")[0] for tool in granted_tools}
    covered = {name for tool in granted_tools for name in TOOL_INTEGRATIONS.get(tool, ())}
    matched = [
        name
        for name, keywords in UNSUPPORTED_INTEGRATIONS.items()
        if name not in covered
        and any(_mentions(lowered, keyword) for keyword in keywords)
        and offered.isdisjoint({name.replace(" ", "_"), name.replace(" ", ""), *keywords})
    ]
    if "gmail" in matched:
        matched = [name for name in matched if name != "email"]  # one warning, not two
    said = " ".join(w.message.lower() for w in warnings if w.kind != "assumption")
    extra = [
        GenerationWarning(
            kind="unsupported_integration",
            message=f"There is no {name} node type yet, so that part of the request is not "
            "included in the proposal.",
        )
        for name in matched
        if not any(keyword in said for keyword in (name, *UNSUPPORTED_INTEGRATIONS[name]))
    ]
    return [*warnings, *extra]
