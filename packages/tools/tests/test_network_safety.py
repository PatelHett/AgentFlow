"""Seam 3 (network): destination allow-list, SSRF protection, redirects, DNS rebinding, limits."""

import asyncio

import httpx
import pytest
from tool_support import ORG_A, FakeResolver, make_rig

from agentflow_tools import ToolError, ToolPermissionError, ToolTimeoutError
from agentflow_tools.http_tool import HttpPolicy, http_request_tool

pytestmark = pytest.mark.anyio

PUBLIC = "93.184.216.34"
ALLOWED = frozenset({"api.example.com", "*.partner.test"})


class Wire:
    """An in-memory network: records every request that actually reaches a 'connection'."""

    def __init__(self, handler: object = None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._handler is not None:
            result = self._handler(request)  # type: ignore[operator]
            if asyncio.iscoroutine(result):
                result = await result
            return result  # type: ignore[no-any-return]
        return httpx.Response(200, text="hello", headers={"content-type": "text/plain"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def _rig(wire: Wire, resolver: FakeResolver | None = None, **policy: object) -> tuple[object, Wire]:
    options: dict[str, object] = {"allowed_hosts": ALLOWED}
    options.update(policy)
    spec = http_request_tool(
        HttpPolicy(**options),  # type: ignore[arg-type]
        resolver=resolver or FakeResolver({"api.example.com": [PUBLIC]}),
        transport=wire.transport,
    )
    return make_rig(spec, granted={ORG_A: {"http.request"}}), wire


async def _get(rig: object, url: str) -> dict[str, object]:
    return await rig.runner.run(rig.request("http.request", {"method": "GET", "url": url}))  # type: ignore[attr-defined,no-any-return]


async def test_an_allowed_destination_is_fetched() -> None:
    rig, wire = _rig(Wire())

    result = await _get(rig, "https://api.example.com/v1/items")

    assert result["status_code"] == 200
    assert result["body_text"] == "hello"
    assert len(wire.requests) == 1


async def test_the_connection_is_pinned_to_the_validated_address_and_keeps_the_host_name() -> None:
    rig, wire = _rig(Wire())

    await _get(rig, "https://api.example.com/v1/items")

    sent = wire.requests[0]
    assert sent.url.host == PUBLIC
    assert sent.headers["host"] == "api.example.com"
    assert sent.extensions["sni_hostname"] == "api.example.com"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.org/",
        "https://api.example.com.evil.org/",
        "https://notapi.example.com/",
        "https://example.com/",
    ],
)
async def test_hosts_outside_the_allow_list_are_denied_without_any_request(url: str) -> None:
    rig, wire = _rig(Wire(), FakeResolver({}, default=[PUBLIC]))

    with pytest.raises(ToolPermissionError):
        await _get(rig, url)

    assert wire.requests == []


async def test_an_empty_allow_list_denies_everything() -> None:
    rig, wire = _rig(Wire(), allowed_hosts=frozenset())

    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://api.example.com/")

    assert wire.requests == []


async def test_wildcard_entries_match_subdomains_only() -> None:
    rig, wire = _rig(Wire(), FakeResolver({}, default=[PUBLIC]))

    await _get(rig, "https://eu.partner.test/x")
    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://partner.test/x")

    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/",  # plain http not allowed by default
        "file:///etc/passwd",
        "gopher://api.example.com/",
        "ftp://api.example.com/",
        "https://user:pass@api.example.com/",  # credentials in the URL
        "https://api.example.com:22/",  # port outside the allow-list
        "https://api.example.com:8443/",
    ],
)
async def test_schemes_ports_and_userinfo_are_restricted(url: str) -> None:
    rig, wire = _rig(Wire())

    with pytest.raises(ToolError):
        await _get(rig, url)

    assert wire.requests == []


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.1.2.3",
        "10.0.0.5",
        "172.16.9.9",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "0.0.0.0",  # noqa: S104
        "100.64.0.1",  # carrier-grade NAT
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::",
    ],
)
async def test_literal_private_loopback_link_local_and_metadata_addresses_are_blocked(
    address: str,
) -> None:
    host = f"[{address}]" if ":" in address else address
    rig, wire = _rig(Wire(), allowed_hosts=frozenset({address}))  # even if someone allow-lists it

    with pytest.raises(ToolPermissionError):
        await _get(rig, f"https://{host}/")

    assert wire.requests == []


async def test_a_name_that_resolves_to_a_private_address_is_blocked() -> None:
    rig, wire = _rig(Wire(), FakeResolver({"api.example.com": ["10.1.2.3"]}))

    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://api.example.com/")

    assert wire.requests == []


async def test_one_private_answer_among_public_ones_blocks_the_destination() -> None:
    rig, wire = _rig(Wire(), FakeResolver({"api.example.com": [PUBLIC, "127.0.0.1"]}))

    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://api.example.com/")

    assert wire.requests == []


async def test_dns_rebinding_cannot_swap_the_address_after_validation() -> None:
    # The first lookup is public, every later lookup is the metadata address. The request must
    # use the address that was validated, never look the name up a second time.
    resolver = FakeResolver({"api.example.com": [[PUBLIC], ["169.254.169.254"]]})
    rig, wire = _rig(Wire(), resolver)

    await _get(rig, "https://api.example.com/")

    assert [r.url.host for r in wire.requests] == [PUBLIC]
    assert resolver.lookups["api.example.com"] == 1


async def test_a_redirect_to_a_private_address_is_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data"})

    rig, wire = _rig(Wire(handler))

    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://api.example.com/")

    assert len(wire.requests) == 1  # the redirect target was never contacted


async def test_a_redirect_to_a_host_outside_the_allow_list_is_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(301, headers={"location": "https://evil.example.org/x"})

    rig, wire = _rig(Wire(handler), FakeResolver({}, default=[PUBLIC]))

    with pytest.raises(ToolPermissionError):
        await _get(rig, "https://api.example.com/")

    assert len(wire.requests) == 1


async def test_a_redirect_to_an_allowed_host_is_followed_and_its_hostname_rechecked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "api.example.com":
            return httpx.Response(302, headers={"location": "https://eu.partner.test/final"})
        return httpx.Response(200, text="final")

    rig, wire = _rig(Wire(handler), FakeResolver({}, default=[PUBLIC]))

    result = await _get(rig, "https://api.example.com/")

    assert result["body_text"] == "final"
    assert result["final_url"] == "https://eu.partner.test/final"
    assert [r.headers["host"] for r in wire.requests] == ["api.example.com", "eu.partner.test"]


async def test_redirect_loops_stop_at_the_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://api.example.com/again"})

    rig, wire = _rig(Wire(handler), max_redirects=3)

    with pytest.raises(ToolError):
        await _get(rig, "https://api.example.com/")

    assert len(wire.requests) == 4


async def test_responses_larger_than_the_limit_are_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 5000)

    rig, _ = _rig(Wire(handler), max_response_bytes=1000)

    with pytest.raises(ToolError):
        await _get(rig, "https://api.example.com/")


async def test_a_slow_destination_hits_the_enforced_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    rig, _ = _rig(Wire(handler), timeout_seconds=0.05)

    with pytest.raises(ToolTimeoutError):
        await _get(rig, "https://api.example.com/")


async def test_the_host_header_cannot_be_overridden_by_the_caller() -> None:
    rig, wire = _rig(Wire())

    with pytest.raises(ToolError):
        await rig.runner.run(  # type: ignore[attr-defined]
            rig.request(  # type: ignore[attr-defined]
                "http.request",
                {
                    "method": "GET",
                    "url": "https://api.example.com/",
                    "headers": {"Host": "169.254.169.254"},
                },
            )
        )

    assert wire.requests == []
