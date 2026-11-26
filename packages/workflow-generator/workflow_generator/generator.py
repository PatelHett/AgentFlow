import re
from collections.abc import Collection

from pydantic import ValidationError

from agentflow_llm import LLMProvider, LLMRequest, LLMStructuredOutputError
from workflow_generator.assemble import assemble_graph
from workflow_generator.errors import InvalidDescriptionError, InvalidModelOutputError
from workflow_generator.prompt import build_messages
from workflow_generator.registry import UNSUPPORTED_INTEGRATIONS
from workflow_generator.schemas import (
    GenerationWarning,
    ModelOutput,
    NodeExplanation,
    WorkflowProposal,
)
from workflow_validation import ValidationContext, validate

MAX_DESCRIPTION_CHARS = 4000
MAX_COMPLETION_TOKENS = 4096  # a proposal is at most 30 small nodes


class WorkflowGenerator:
    """Description in, proposal out. Holds only an LLM provider: it has no executor, no database
    and no credentials, so generating can never run, save or authorize anything."""

    def __init__(self, provider: LLMProvider, context: ValidationContext | None = None) -> None:
        self._provider = provider
        self._context = context or ValidationContext()

    async def generate(self, description: str) -> WorkflowProposal:
        text = description.strip()
        if not text:
            raise InvalidDescriptionError("description is empty")
        if len(text) > MAX_DESCRIPTION_CHARS:
            raise InvalidDescriptionError(f"description exceeds {MAX_DESCRIPTION_CHARS} characters")

        tools = [t for t in self._context.tools if t.granted]
        request = LLMRequest(
            messages=build_messages(text, tools),
            temperature=0,
            max_tokens=MAX_COMPLETION_TOKENS,
        )
        try:
            output = (await self._provider.complete_structured(request, ModelOutput)).data
        except (LLMStructuredOutputError, ValidationError) as exc:
            raise InvalidModelOutputError(
                "model output does not match the proposal schema"
            ) from exc

        graph = assemble_graph(output, frozenset(t.name for t in tools))
        return WorkflowProposal(
            graph=graph,
            explanations=[
                NodeExplanation(node_id=n.id, explanation=n.explanation) for n in output.nodes
            ],
            warnings=_with_unsupported_integrations(
                text, list(output.warnings), frozenset(t.name for t in tools)
            ),
            clarification_questions=list(output.clarification_questions),
            validation=validate(graph, self._context),
        )


def _mentions(text: str, keyword: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text) is not None


def _with_unsupported_integrations(
    description: str, warnings: list[GenerationWarning], granted_tools: Collection[str] = ()
) -> list[GenerationWarning]:
    """Deterministic backstop: warn about known-unsupported integrations the model did not.

    Whole-word matching only, and an integration the organization has a granted tool namespace
    for (``email.search`` covers "email") is not unsupported."""
    lowered = description.lower()
    offered = {tool.split(".")[0] for tool in granted_tools}
    matched = [
        name
        for name, keywords in UNSUPPORTED_INTEGRATIONS.items()
        if any(_mentions(lowered, keyword) for keyword in keywords)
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
