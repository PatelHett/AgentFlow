from __future__ import annotations

from pydantic import BaseModel, ValidationError

from agentflow_llm.errors import LLMStructuredOutputError
from agentflow_llm.models import LLMResponse, StructuredResponse


def parse_structured[T: BaseModel](response: LLMResponse, schema: type[T]) -> StructuredResponse[T]:
    """Validate the model's text against the caller's pydantic schema."""
    try:
        data = schema.model_validate_json(response.content)
    except ValidationError as exc:
        # Report which fields failed, never the input values (they may be sensitive).
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or '<root>'}: {e['type']}" for e in exc.errors()
        )
        raise LLMStructuredOutputError(
            f"Model output does not match {schema.__name__}: {problems}",
            raw_output=response.content,
            correlation_id=response.correlation_id,
        ) from exc
    return StructuredResponse(data=data, response=response)
