from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from decimal import Decimal

from pydantic import BaseModel, ValidationError

from agentflow_llm.errors import LLMStructuredOutputError
from agentflow_llm.models import LLMRequest, LLMResponse, Message, StructuredResponse, Usage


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


def _sum_costs(costs: list[Decimal | None]) -> Decimal | None:
    if any(c is None for c in costs):
        return None
    return sum((c for c in costs if c is not None), Decimal(0))


async def structured_with_retry[T: BaseModel](
    complete: Callable[[LLMRequest], Awaitable[LLMResponse]],
    request: LLMRequest,
    schema: type[T],
    *,
    retries: int,
    embed_schema: bool,
) -> StructuredResponse[T]:
    """Ask for JSON, validate locally and, if it fails, re-ask up to ``retries`` times.

    A retry re-sends the schema and the validation message (field names and error types only),
    never the model's raw output as an instruction. Usage is summed over every attempt so cost
    and quotas see the real number of tokens spent.
    """
    instruction = (
        "Respond with a single JSON object that matches this JSON Schema, and nothing else: "
        f"{json.dumps(schema.model_json_schema())}"
    )
    base = list(request.messages)
    if embed_schema:
        base = [Message(role="system", content=instruction), *base]
    attempt_request = request.model_copy(update={"messages": base})
    prompt = completion = 0
    costs: list[Decimal | None] = []
    attempts = 0
    while True:
        response = await complete(attempt_request)
        prompt += response.usage.prompt_tokens
        completion += response.usage.completion_tokens
        costs.append(response.usage.estimated_cost_usd)
        response = response.model_copy(
            update={
                "usage": Usage(
                    prompt_tokens=prompt,
                    completion_tokens=completion,
                    estimated_cost_usd=_sum_costs(costs),
                )
            }
        )
        try:
            return parse_structured(response, schema)
        except LLMStructuredOutputError as exc:
            if attempts >= retries:
                raise
            attempts += 1
            correction = Message(
                role="user",
                content=f"Your previous answer was not valid: {exc} {instruction} "
                "Answer again with only the JSON.",
            )
            attempt_request = request.model_copy(update={"messages": [*base, correction]})
