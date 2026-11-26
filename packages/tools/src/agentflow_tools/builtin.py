"""The built-in tool set, registered by trusted startup code (worker and API)."""

from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from agentflow_llm import LLMProvider
from agentflow_tools.calendar_tool import calendar_lookup_tool
from agentflow_tools.http_tool import http_request_tool
from agentflow_tools.mail_tools import email_search_tool, email_summarize_tool, mailbox_read_tool
from agentflow_tools.memory import MemoryStore, memory_tools
from agentflow_tools.netguard import HttpPolicy, Resolver, system_resolver
from agentflow_tools.registry import ToolRegistry
from agentflow_tools.text_tools import json_extract_tool, text_transform_tool
from agentflow_tools.web_fetch import WebFetchLimiter, WebFetchPolicy, web_fetch_tool
from agentflow_tools.web_search import WebSearchDependencies, web_search_tool

BUILTIN_TOOL_NAMES = (
    "http.request",
    "web.fetch",
    "text.transform",
    "json.extract",
    "email.search",
    "mailbox.read",
    "email.summarize",
    "calendar.lookup",
    "web.search",
    "memory.read",
    "memory.list",
    "memory.write",
    "memory.delete",
)


@dataclass(frozen=True)
class BuiltinDependencies:
    """Everything the built-in tools need from the host. Nothing here is user-controlled."""

    llm_provider: Callable[[], LLMProvider] | None = None
    http_policy: HttpPolicy = field(default_factory=HttpPolicy)  # default: no destination allowed
    resolver: Resolver = system_resolver
    transport: httpx.AsyncBaseTransport | None = None
    web_search: WebSearchDependencies = field(default_factory=WebSearchDependencies)  # ADR-021
    web_fetch_policy: WebFetchPolicy = field(default_factory=WebFetchPolicy)  # ADR-022
    web_fetch_limiter: WebFetchLimiter | None = None  # shared per worker; None = a fresh one
    memory: MemoryStore | None = None  # ADR-026; None: the tools exist but every call fails


def default_tool_registry(deps: BuiltinDependencies | None = None) -> ToolRegistry:
    """A sealed registry holding exactly the built-in tools."""
    deps = deps or BuiltinDependencies()
    registry = ToolRegistry()
    registry.register(
        http_request_tool(deps.http_policy, resolver=deps.resolver, transport=deps.transport)
    )
    registry.register(
        web_fetch_tool(
            deps.web_fetch_policy,
            resolver=deps.resolver,
            transport=deps.transport,
            limiter=deps.web_fetch_limiter,
        )
    )
    registry.register(text_transform_tool())
    registry.register(json_extract_tool())
    registry.register(email_search_tool())
    registry.register(mailbox_read_tool())
    registry.register(email_summarize_tool(deps.llm_provider))
    registry.register(calendar_lookup_tool())
    registry.register(web_search_tool(deps.web_search))
    for spec in memory_tools(deps.memory):
        registry.register(spec)
    registry.seal()
    return registry
