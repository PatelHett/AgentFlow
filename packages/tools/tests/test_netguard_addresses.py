"""Seam 3 (network), address forms: every spelling of a private destination is refused.

The allow-list in these tests deliberately CONTAINS the dangerous spellings and the resolver
answers with a public address, so only the address checks can stop a call.
"""

import pytest
from tool_support import FakeResolver

from agentflow_tools import ToolError, ToolPermissionError
from agentflow_tools.netguard import HttpPolicy, is_blocked_address, validate_destination

pytestmark = pytest.mark.anyio

PUBLIC = "93.184.216.34"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.5.4",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",  # noqa: S104
        "100.64.0.1",  # carrier-grade NAT
        "100.127.255.254",
        "::1",
        "::",
        "::127.0.0.1",  # IPv4-compatible IPv6 (::/96)
        "::10.0.0.1",
        "::169.254.169.254",
        "::ffff:127.0.0.1",  # IPv4-mapped
        "::ffff:10.0.0.1",
        "::ffff:100.64.0.1",
        "2002:7f00:1::",  # 6to4 of 127.0.0.1
        "2002:0a00:0001::",  # 6to4 of 10.0.0.1
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
        "fe80::1",
        "fe80::1%eth0",
        "fc00::1",
        "fd12:3456::1",
        "ff02::1",
    ],
)
def test_non_public_addresses_are_blocked(address: str) -> None:
    assert is_blocked_address(address) is True


@pytest.mark.parametrize(
    "address",
    [
        PUBLIC,
        "8.8.8.8",
        "100.128.0.1",  # just outside 100.64.0.0/10
        "2606:4700:4700::1111",
        "::ffff:93.184.216.34",
        "64:ff9b::5db8:d822",  # NAT64 of a public address
        "2002:5db8:d822::",  # 6to4 of a public address
    ],
)
def test_public_addresses_are_not_blocked(address: str) -> None:
    assert is_blocked_address(address) is False


_ALLOWED = frozenset(
    {
        "api.example.com",
        "2130706433",
        "0x7f.0.0.1",
        "0177.0.0.1",
        "0x7f000001",
        "127.1",
        "localhost",
        "foo.localhost",
        "100.64.0.1",
        "evil.test",
    }
)


def _policy() -> HttpPolicy:
    return HttpPolicy(allowed_hosts=_ALLOWED)


@pytest.mark.parametrize(
    "url",
    [
        "https://2130706433/",  # decimal integer IP
        "https://0x7f000001/",  # hex integer IP
        "https://0x7f.0.0.1/",  # hex dotted
        "https://0177.0.0.1/",  # octal dotted
        "https://127.1/",  # short form
        "https://100.64.0.1/",
        "https://[::127.0.0.1]/",
        "https://[::10.0.0.1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://[2002:7f00:1::]/",
        "https://[64:ff9b::7f00:1]/",
        "https://[fe80::1]/",
    ],
)
async def test_every_spelling_of_a_private_address_is_refused_even_if_the_resolver_lies(
    url: str,
) -> None:
    with pytest.raises(ToolError):  # httpx itself rejects some spellings as invalid URLs
        await validate_destination(url, _policy(), FakeResolver({}, default=[PUBLIC]))


@pytest.mark.parametrize(
    "url",
    ["https://localhost/", "https://LOCALHOST/", "https://localhost./", "https://foo.localhost/"],
)
async def test_localhost_variants_are_refused_through_their_resolution(url: str) -> None:
    with pytest.raises(ToolPermissionError):
        await validate_destination(url, _policy(), FakeResolver({}, default=["127.0.0.1"]))


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com@127.0.0.1/",
        "https://127.0.0.1@api.example.com/",
        "https://user:pw@api.example.com/",
        "https://api.example.com%40evil.test/",
    ],
)
async def test_userinfo_tricks_are_refused_or_never_reach_another_host(url: str) -> None:
    try:
        destination = await validate_destination(url, _policy(), FakeResolver({}, default=[PUBLIC]))
    except ToolError:
        return
    # if it is accepted at all, the host actually connected to must be an allow-listed name
    assert destination.host in _ALLOWED
    assert destination.host != "127.0.0.1"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com#@evil.example/",
        "https://evil.example\\@api.example.com/",
        "https://api.example.com.evil.example/",
        "https://evilapi.example.com/",
        "https://xn--pi-7cd.example.com/",  # punycode of a Cyrillic look-alike
        "https://аpi.example.com/",  # Cyrillic a: not the allow-listed name
        "https://exämple.com/",
    ],
)
async def test_look_alike_hosts_are_not_the_allow_listed_host(url: str) -> None:
    try:
        destination = await validate_destination(url, _policy(), FakeResolver({}, default=[PUBLIC]))
    except ToolError:
        return
    assert destination.host in _ALLOWED  # never a host that merely looks like an allowed one
    assert destination.host == "api.example.com" or "evil" not in destination.host


@pytest.mark.parametrize(
    "url",
    ["https://api.example.com./v1", "https://API.Example.COM/v1", "https://Api.Example.Com:443/"],
)
async def test_trailing_dot_and_mixed_case_spell_the_same_allowed_host(url: str) -> None:
    destination = await validate_destination(url, _policy(), FakeResolver({}, default=[PUBLIC]))

    assert destination.host == "api.example.com"
    assert destination.address == PUBLIC


async def test_idn_hosts_are_matched_by_their_punycode_form() -> None:
    policy = HttpPolicy(allowed_hosts=frozenset({"xn--bcher-kva.example"}))

    destination = await validate_destination(
        "https://bücher.example/", policy, FakeResolver({}, default=[PUBLIC])
    )

    assert destination.host == "xn--bcher-kva.example"
