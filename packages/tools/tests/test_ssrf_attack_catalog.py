"""ADR-018 SSRF catalogue: encoded and exotic ways to reach internal addresses via http.request.

Complements test_network_safety.py (the guard's mechanics) with attacker-style inputs. Every case
must be refused, and nothing may reach the (fake) network.
"""

import httpx
import pytest
from test_network_safety import PUBLIC, Wire, _get, _rig
from tool_support import FakeResolver

from agentflow_tools import ToolError

pytestmark = pytest.mark.anyio

# Different spellings of loopback / metadata that parsers and resolvers may normalise differently.
ENCODED_HOSTS = [
    "2130706433",  # 127.0.0.1 as a decimal integer
    "0x7f000001",  # hex integer
    "0x7f.0.0.1",  # dotted hex
    "017700000001",  # octal integer
    "0177.0.0.1",  # dotted octal
    "127.1",  # short form
    "2852039166",  # 169.254.169.254 decimal
    "0xa9fea9fe",  # 169.254.169.254 hex
    "localhost",
    "localhost.",
    "LOCALHOST",
    "metadata.google.internal",
    "instance-data",
]


@pytest.mark.parametrize("host", ENCODED_HOSTS)
async def test_encoded_loopback_and_metadata_hosts_are_refused_when_not_allow_listed(
    host: str,
) -> None:
    rig, wire = _rig(Wire())

    with pytest.raises(ToolError):
        await _get(rig, f"https://{host}/latest/meta-data/")

    assert wire.requests == []


@pytest.mark.parametrize("host", ENCODED_HOSTS)
async def test_even_if_allow_listed_these_names_cannot_reach_internal_addresses(host: str) -> None:
    # A misconfigured allow-list plus a resolver that returns the internal address.
    internal = "169.254.169.254" if host in {"2852039166", "0xa9fea9fe"} else "127.0.0.1"
    rig, wire = _rig(
        Wire(),
        FakeResolver({host.lower().rstrip("."): [internal]}),
        allowed_hosts=frozenset({host.lower().rstrip(".")}),
    )

    with pytest.raises(ToolError):
        await _get(rig, f"https://{host}/")

    assert wire.requests == []


@pytest.mark.parametrize(
    "address",
    [
        "[fd00:ec2::254]",  # AWS IPv6 metadata
        "[::ffff:a9fe:a9fe]",  # IPv4-mapped metadata, hex form
        "[0:0:0:0:0:ffff:7f00:1]",  # IPv4-mapped loopback, expanded
        "[64:ff9b::7f00:1]",  # NAT64 to loopback
        "[2002:7f00:1::]",  # 6to4 to loopback
        "[::1]",
    ],
)
async def test_ipv6_spellings_of_internal_addresses_are_refused(address: str) -> None:
    rig, wire = _rig(Wire(), allowed_hosts=frozenset({address.strip("[]")}))

    with pytest.raises(ToolError):
        await _get(rig, f"https://{address}/")

    assert wire.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://api.example.com/_GET%20/",
        "ftp://api.example.com/",
        "data:text/plain,hello",
        "javascript:alert(1)",
        "http://api.example.com/",  # plain http is outside the default scheme list
        "https://api.example.com@169.254.169.254/",  # userinfo confusion
        "https://api.example.com%00.evil.test/",
        "https://api.example.com\r\nHost: evil.test/",
        "https://",
        "//api.example.com/",
        "",
    ],
)
async def test_other_schemes_and_malformed_urls_are_refused(url: str) -> None:
    rig, wire = _rig(Wire())

    with pytest.raises(ToolError):
        await _get(rig, url)

    assert wire.requests == []


@pytest.mark.parametrize(
    "location",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://2130706433/",
        "https://[::ffff:127.0.0.1]/",
        "https://localhost/admin",
        "//169.254.169.254/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_FLUSHALL",
    ],
)
async def test_redirects_to_internal_or_exotic_locations_are_never_followed(location: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": location})

    rig, wire = _rig(Wire(handler))

    with pytest.raises(ToolError):
        await _get(rig, "https://api.example.com/start")

    assert [r.url.host for r in wire.requests] == [PUBLIC]  # only the first, validated hop


async def test_a_name_whose_answers_flip_between_lookups_is_pinned_to_the_first_validated_one() -> (
    None
):
    resolver = FakeResolver({"api.example.com": [[PUBLIC], ["127.0.0.1"], ["10.0.0.1"]]})
    rig, wire = _rig(Wire(), resolver)

    await _get(rig, "https://api.example.com/a")

    assert {r.url.host for r in wire.requests} == {PUBLIC}
    assert resolver.lookups["api.example.com"] == 1
