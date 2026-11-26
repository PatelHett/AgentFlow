"""``http.request``: an HTTP call restricted to allow-listed destinations (SSRF-protected)."""

from typing import Any, Literal
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, ConfigDict, Field

from agentflow_tools.errors import ToolExecutionError, ToolInputError
from agentflow_tools.netguard import HttpPolicy, Resolver, system_resolver, validate_destination
from agentflow_tools.redaction import SAFE_HEADERS
from agentflow_tools.spec import ToolContext, ToolSpec, narrow

__all__ = ["HttpPolicy", "http_request_tool"]

_REDIRECTS = {301, 302, 303, 307, 308}
_SAFE_METHODS = {"GET", "HEAD"}
_FORBIDDEN_HEADERS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "upgrade",
    "proxy-authorization",
    "proxy-connection",
    "te",
}
_KEEP_ON_NEW_HOST = SAFE_HEADERS | {"user-agent"}  # anything else may carry a credential


class HttpRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(min_length=1, max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    body: str | None = Field(default=None, max_length=100_000)


class HttpRequestOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status_code: int
    content_type: str | None
    body_text: str
    final_url: str


def http_request_tool(
    policy: HttpPolicy,
    *,
    resolver: Resolver = system_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ToolSpec:
    async def handler(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
        data = narrow(data, HttpRequestInput)
        return await _fetch(data, policy, resolver, transport)

    return ToolSpec(
        name="http.request",
        description="Call an HTTP endpoint on an allow-listed host.",
        input_model=HttpRequestInput,
        output_model=HttpRequestOutput,
        handler=handler,
        timeout_seconds=policy.timeout_seconds,
        approval_predicate=lambda data: data.method not in _SAFE_METHODS,
        idempotent=True,
        side_effects="write",
        egress=True,  # the URL, headers and body leave the platform (ADR-031)
    )


async def _fetch(
    data: HttpRequestInput,
    policy: HttpPolicy,
    resolver: Resolver,
    transport: httpx.AsyncBaseTransport | None,
) -> HttpRequestOutput:
    headers = _clean_headers(data.headers, policy)
    method, body, url = data.method, data.body, data.url
    # trust_env=False: no proxy from the environment, which would bypass address pinning.
    async with httpx.AsyncClient(
        transport=transport or httpx.AsyncHTTPTransport(),
        timeout=policy.timeout_seconds,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        previous_host: str | None = None
        for _ in range(policy.max_redirects + 1):
            destination = await validate_destination(url, policy, resolver)
            if previous_host is not None and destination.host != previous_host:
                # another host gets neither the body (307/308 would replay it) nor any header that
                # is not known to be harmless; the redirect is followed with what is left
                body = None
                headers = {k: v for k, v in headers.items() if k.lower() in _KEEP_ON_NEW_HOST}
            sent = {**headers, "Host": destination.host_header}
            request = client.build_request(
                method,
                destination.url.copy_with(host=destination.address),
                headers=sent,
                content=body,
                extensions={"sni_hostname": destination.host},
            )
            response = await client.send(request, stream=True)
            try:
                content = await _read_limited(response, policy.max_response_bytes)
            finally:
                await response.aclose()
            location = response.headers.get("location")
            if response.status_code in _REDIRECTS and location:
                url = urljoin(str(destination.url), location)
                previous_host = destination.host
                if response.status_code == 303 or (
                    response.status_code in {301, 302} and method not in _SAFE_METHODS
                ):
                    method, body = "GET", None
                continue
            return HttpRequestOutput(
                status_code=response.status_code,
                content_type=response.headers.get("content-type"),
                body_text=content.decode(response.encoding or "utf-8", errors="replace"),
                final_url=str(destination.url),
            )
    raise ToolExecutionError("too many redirects")


def _clean_headers(headers: dict[str, str], policy: HttpPolicy) -> dict[str, str]:
    cleaned = {"User-Agent": policy.user_agent}
    for name, value in headers.items():
        if name.lower() in _FORBIDDEN_HEADERS:
            raise ToolInputError(f"header {name!r} may not be set")
        if "\r" in name + value or "\n" in name + value:
            raise ToolInputError("header values may not contain line breaks")
        cleaned[name] = value
    return cleaned


async def _read_limited(response: httpx.Response, limit: int) -> bytes:
    received = bytearray()
    async for chunk in response.aiter_bytes():
        received.extend(chunk)
        if len(received) > limit:
            raise ToolExecutionError(f"response is larger than {limit} bytes")
    return bytes(received)
