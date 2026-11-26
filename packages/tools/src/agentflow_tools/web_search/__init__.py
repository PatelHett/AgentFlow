"""Web search (ADR-021): the ``web.search`` tool, the Search Provider port and its adapters."""

from agentflow_tools.web_search.errors import (
    SearchEngineBlocked,
    SearchLimitExceeded,
    SearchProviderError,
    SearchProviderUnavailable,
    SearchTimeout,
)
from agentflow_tools.web_search.guard import (
    InMemorySearchBudget,
    InMemorySearchCache,
    SearchBudget,
    SearchCache,
)
from agentflow_tools.web_search.mock import MockSearchProvider
from agentflow_tools.web_search.model import (
    EngineFailure,
    EngineStatus,
    SearchProvider,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from agentflow_tools.web_search.tool import (
    WebSearchDependencies,
    WebSearchInput,
    WebSearchOutput,
    web_search_tool,
)

__all__ = [
    "EngineFailure",
    "EngineStatus",
    "InMemorySearchBudget",
    "InMemorySearchCache",
    "MockSearchProvider",
    "SearchBudget",
    "SearchCache",
    "SearchEngineBlocked",
    "SearchLimitExceeded",
    "SearchProvider",
    "SearchProviderError",
    "SearchProviderUnavailable",
    "SearchRequest",
    "SearchResponse",
    "SearchResult",
    "SearchTimeout",
    "WebSearchDependencies",
    "WebSearchInput",
    "WebSearchOutput",
    "web_search_tool",
]
