"""The Search Provider port and its typed request and response (ADR-021)."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

EngineFailure = Literal["timeout", "blocked", "error"]


class SearchRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str
    max_results: int = Field(ge=1, le=20)
    language: str | None = None


class SearchResult(BaseModel):
    """One hit. Every field comes from a third party: it is Untrusted Content (ADR-031)."""

    model_config = ConfigDict(extra="forbid")

    title: str
    url: str
    snippet: str
    published_date: str | None = None
    source_engine: list[str] = Field(default_factory=list)


class EngineStatus(BaseModel):
    """What one upstream engine did for a query (``error`` is None when it answered)."""

    model_config = ConfigDict(extra="forbid")

    engine: str
    error: EngineFailure | None = None


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    results: list[SearchResult]
    engines: list[EngineStatus] = Field(default_factory=list)


class SearchProvider(Protocol):
    """The engine behind ``web.search``. Adapters raise the normalized errors of ``errors``."""

    name: str

    async def search(self, request: SearchRequest) -> SearchResponse: ...
