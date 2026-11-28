"""The AI workflow assistant (ADR-009 generator, ADR-034 chat builder and field fill).

Proposals only: nothing here persists or executes anything; creating or changing a workflow
stays a separate, explicit user action. Both entry points need the right to edit workflows, and
the allow-lists the model is held to (granted tools, published Agent Versions) are read here
from the database, after authorization, and enforced in code by ``workflow_generator``.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from agentflow_llm import LLMConfigurationError, LLMError, LLMProvider, LLMTransientError
from agentflow_tools.validation import agent_version_info
from app.repositories.agents import AgentVersionRepository
from app.repositories.scoped import OrgScope
from app.services.authorization import Permission, require
from app.services.errors import (
    GenerationFailedError,
    GenerationUnavailableError,
    SuggestionRejectedError,
)
from app.services.tools import ToolService, registered_tools
from workflow_generator import (
    ChatTurn,
    ConfigSuggestion,
    FieldFiller,
    GeneratorError,
    InvalidFieldFillRequestError,
    InvalidModelOutputError,
    PublishedAgent,
    WorkflowGenerator,
    WorkflowProposal,
)
from workflow_validation import ValidationContext, agent_version_ids

MAX_LISTED_AGENTS = 50


@dataclass(frozen=True)
class AssistantContext:
    """What the assistant may know about this organization: the validator's context (granted
    tools, the caller's connections, the Agent Versions it may name) and the published Agents."""

    validation: ValidationContext
    agents: tuple[PublishedAgent, ...]


def assistant_context(
    session: Session, scope: OrgScope, graphs: Sequence[Mapping[str, Any] | None] = ()
) -> AssistantContext:
    """Granted tools (default-deny, ADR-012) and the published Agent Versions of active Agents of
    this organization; versions already named on the canvas stay usable when still allowed."""
    on_canvas: list[uuid.UUID] = []
    for graph in graphs:
        for raw in agent_version_ids(graph) if graph else []:
            try:
                on_canvas.append(uuid.UUID(raw))
            except ValueError:
                continue
    rows = AgentVersionRepository(session, scope).published(on_canvas, limit=MAX_LISTED_AGENTS)
    registry = registered_tools()
    validation = ToolService(session, scope).validation_context()
    validation = validation.model_copy(
        update={
            "agent_versions": tuple(
                agent_version_info(
                    str(version.id), version.config, registry, agent_id=str(agent.id)
                )
                for version, agent in rows
            )
        }
    )
    agents = tuple(
        PublishedAgent(
            version_id=str(version.id),
            name=f"{agent.name} (version {version.version})",
            description=agent.description or "",
        )
        for version, agent in rows
    )
    return AssistantContext(validation=validation, agents=agents)


class GenerationService:
    def __init__(self, session: Session, scope: OrgScope, provider: LLMProvider | None) -> None:
        self._session = session
        self._scope = scope
        self._provider = provider

    def _ready(self) -> LLMProvider:
        require(self._scope, Permission.WORKFLOW_WRITE)  # before anything reveals configuration
        if self._provider is None:
            raise GenerationUnavailableError("no LLM provider is configured")
        return self._provider

    async def generate(
        self,
        description: str,
        history: Sequence[ChatTurn] = (),
        current_graph: Mapping[str, Any] | None = None,
    ) -> WorkflowProposal:
        provider = self._ready()
        context = assistant_context(self._session, self._scope, [current_graph])
        generator = WorkflowGenerator(provider, context.validation, agents=context.agents)
        try:
            return await generator.generate(
                description, history=history, current_graph=current_graph
            )
        except (LLMConfigurationError, LLMTransientError) as exc:
            raise GenerationUnavailableError(
                "LLM provider unavailable", code="PROVIDER_UNAVAILABLE"
            ) from exc
        except (GeneratorError, LLMError) as exc:
            raise GenerationFailedError("proposal could not be generated") from exc

    async def suggest_config(  # noqa: PLR0913
        self,
        *,
        node_type: str,
        node_id: str,
        instruction: str,
        current_config: Mapping[str, Any],
        graph: Mapping[str, Any],
    ) -> ConfigSuggestion:
        provider = self._ready()
        context = assistant_context(self._session, self._scope, [graph])
        filler = FieldFiller(provider, context.validation, agents=context.agents)
        try:
            return await filler.suggest(
                node_type=node_type,
                node_id=node_id,
                instruction=instruction,
                current_config=current_config,
                graph=graph,
            )
        except (LLMConfigurationError, LLMTransientError) as exc:
            raise GenerationUnavailableError(
                "LLM provider unavailable", code="PROVIDER_UNAVAILABLE"
            ) from exc
        except (InvalidFieldFillRequestError, InvalidModelOutputError) as exc:
            raise SuggestionRejectedError(str(exc)) from exc
        except (GeneratorError, LLMError) as exc:
            raise SuggestionRejectedError("the model did not return a usable answer") from exc
