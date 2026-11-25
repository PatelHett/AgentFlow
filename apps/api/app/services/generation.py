from agentflow_llm import LLMConfigurationError, LLMError, LLMProvider, LLMTransientError
from app.repositories.scoped import OrgScope
from app.services.authorization import Permission, require
from app.services.errors import GenerationFailedError, GenerationUnavailableError
from workflow_generator import GeneratorError, WorkflowGenerator, WorkflowProposal
from workflow_validation import ValidationContext


class GenerationService:
    """Turns a description into a proposal. Persists nothing and executes nothing; creating the
    workflow stays a separate, explicit user action. Needs the same right as editing workflows."""

    def __init__(
        self,
        scope: OrgScope,
        provider: LLMProvider | None,
        context: ValidationContext | None = None,
    ) -> None:
        self._scope = scope
        self._provider = provider
        self._context = context

    async def generate(self, description: str) -> WorkflowProposal:
        require(self._scope, Permission.WORKFLOW_WRITE)  # before anything reveals configuration
        if self._provider is None:
            raise GenerationUnavailableError("no LLM provider is configured")
        try:
            return await WorkflowGenerator(self._provider, self._context).generate(description)
        except (LLMConfigurationError, LLMTransientError) as exc:
            raise GenerationUnavailableError("LLM provider unavailable") from exc
        except (GeneratorError, LLMError) as exc:
            raise GenerationFailedError("proposal could not be generated") from exc
