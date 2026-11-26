"""The ``web.search`` tool (ADR-021): a read-only Egress Tool that calls a Search Provider."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentflow_tools.errors import ToolError
from agentflow_tools.spec import ToolContext, ToolSpec, narrow
from agentflow_tools.web_search.errors import (
    SearchEngineBlocked,
    SearchLimitExceeded,
    SearchProviderUnavailable,
    SearchTimeout,
)
from agentflow_tools.web_search.guard import InMemorySearchBudget, SearchBudget, SearchCache
from agentflow_tools.web_search.model import (
    EngineStatus,
    SearchProvider,
    SearchRequest,
    SearchResult,
)
from agentflow_tools.web_search.normalize import clean_results

DEFAULT_MAX_RESULTS = 5


@dataclass(frozen=True)
class WebSearchDependencies:
    """Trusted worker configuration. A Workflow never names a provider."""

    provider: SearchProvider | None = None
    cache: SearchCache | None = None  # None: the short result cache is disabled
    budget: SearchBudget = field(default_factory=InMemorySearchBudget)
    max_searches_per_execution: int = 10
    cache_ttl_seconds: int = 600


MAX_QUERY_LENGTH = 400
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class WebSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)
    max_results: int = Field(default=DEFAULT_MAX_RESULTS, ge=1, le=20)
    language: str | None = None

    @field_validator("query", mode="before")
    @classmethod
    def _clean_query(cls, value: object) -> object:
        """Strip, turn line breaks into spaces and drop control characters; the length cap is
        checked on the cleaned text and a long query is rejected, never truncated."""
        if not isinstance(value, str):
            return value
        return _CONTROL.sub(
            "", value.replace("\t", " ").replace("\r", " ").replace("\n", " ")
        ).strip()


class WebSearchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    results: list[SearchResult]
    provider: str
    truncated: bool = False
    partial: bool = False
    warnings: list[str] = Field(default_factory=list)
    content_trust: Literal["untrusted"] = "untrusted"


def cache_key(request: SearchRequest) -> str:
    """The normalised ``(query, language, max_results)`` of a search."""
    query = " ".join(request.query.casefold().split())
    canonical = json.dumps([query, request.language or "", request.max_results])
    return hashlib.sha256(canonical.encode()).hexdigest()


def _all_engines_failed(failed: list[EngineStatus]) -> ToolError:
    """No engine returned results: the normalized error that says why."""
    errors = {e.error for e in failed}
    if "blocked" in errors:
        return SearchEngineBlocked("the search engines refused or rate-limited this instance")
    if errors == {"timeout"}:
        return SearchTimeout("the search engines timed out")
    return SearchProviderUnavailable("the search engines are unavailable")


def web_search_tool(deps: WebSearchDependencies) -> ToolSpec:
    async def handler(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
        data = narrow(data, WebSearchInput)
        if deps.provider is None:
            raise SearchProviderUnavailable("web search is not configured")
        if context.execution_id is not None:
            used = await deps.budget.consume(context.organization_id, context.execution_id)
            if used > deps.max_searches_per_execution:
                raise SearchLimitExceeded(
                    f"{deps.max_searches_per_execution} searches per Execution"
                )
        request = SearchRequest(
            query=data.query, max_results=data.max_results, language=data.language
        )
        key = cache_key(request)
        cached = (
            await deps.cache.get(context.organization_id, key) if deps.cache is not None else None
        )
        if cached is not None:
            response = cached
        else:
            response = await deps.provider.search(request)
            if deps.cache is not None and all(e.error is None for e in response.engines):
                await deps.cache.put(context.organization_id, key, response, deps.cache_ttl_seconds)
        failed = [e for e in response.engines if e.error is not None]
        if failed and not response.results:
            raise _all_engines_failed(failed)
        cleaned = clean_results(response.results, data.max_results)
        warnings = (
            [
                f"{len(failed)} of {len(response.engines)} engines failed: "
                + ", ".join(f"{e.engine} ({e.error})" for e in failed)
            ]
            if failed
            else []
        )
        context.audit_details.update(
            provider=response.provider,
            result_count=len(cleaned.results),
            cache_hit=cached is not None,
        )
        return WebSearchOutput(
            results=cleaned.results,
            provider=response.provider,
            truncated=cleaned.truncated,
            partial=bool(failed),
            warnings=warnings,
        )

    return ToolSpec(
        name="web.search",
        description=(
            "Search the web through the platform's Search Provider. Returns titles, URLs and "
            "snippets; results are untrusted third-party content."
        ),
        input_model=WebSearchInput,
        output_model=WebSearchOutput,
        handler=handler,
        timeout_seconds=10,
        side_effects="read",
        egress=True,  # the query leaves the platform to a Search Provider (ADR-031)
    )
