"""Outbound destination control: allow-list plus SSRF protection.

Checks, in order: scheme, no credentials in the URL, port, host allow-list, then the addresses the
host resolves to (every one must be a public address). The caller connects to the address that was
validated here, so a second DNS answer can never swap in a private address (DNS rebinding).
"""

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from agentflow_tools.errors import ToolExecutionError, ToolInputError, ToolPermissionError

Resolver = Callable[[str, int], Awaitable[list[str]]]

_DEFAULT_PORTS = {"http": 80, "https": 443}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# IPv4-compatible IPv6 (deprecated): ``::127.0.0.1`` is_global on some Python versions.
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
# integer, octal, hex and short IPv4 spellings that getaddrinfo/inet_aton accept
_NUMERIC_HOST = re.compile(r"^(0x[0-9a-f]+|\d+)(\.(0x[0-9a-f]+|\d+))*$", re.IGNORECASE)


@dataclass(frozen=True)
class HttpPolicy:
    """Trusted configuration of the HTTP tool. The default allows no destination at all."""

    allowed_hosts: frozenset[str] = frozenset()  # exact names or "*.suffix" wildcards
    allow_any_public_host: bool = (
        False  # web.fetch (ADR-022): any host, every address still checked
    )
    allowed_schemes: frozenset[str] = frozenset({"https"})
    allowed_ports: frozenset[int] = frozenset({80, 443})
    max_redirects: int = 3
    max_response_bytes: int = 1_000_000
    timeout_seconds: float = 10.0
    user_agent: str = field(default="AgentFlow-Tool/1.0")


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    return sorted({str(info[4][0]) for info in infos})


def is_blocked_address(address: str) -> bool:
    """True for anything that is not a public unicast address (private, loopback, link-local,
    metadata, carrier-grade NAT, multicast, reserved, unspecified), unwrapping IPv4-in-IPv6."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _IPV4_COMPATIBLE:
            return True
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
    return bool(not ip.is_global or ip.is_multicast or ip.is_unspecified)


def host_allowed(host: str, allowed: frozenset[str]) -> bool:
    for entry in allowed:
        pattern = entry.lower()
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and len(host) > len(pattern) - 1:
                return True
        elif host == pattern:
            return True
    return False


@dataclass(frozen=True)
class Destination:
    url: httpx.URL
    host: str
    port: int
    address: str  # the validated address to connect to

    @property
    def host_header(self) -> str:
        default = _DEFAULT_PORTS.get(self.url.scheme)
        return self.host if self.port == default else f"{self.host}:{self.port}"


def _literal_ip(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if _NUMERIC_HOST.match(host):
        try:  # 2130706433, 0x7f.0.0.1, 0177.0.0.1, 127.1: the resolver would read these as IPs
            return socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            return None
    return None


async def validate_destination(url: str, policy: HttpPolicy, resolver: Resolver) -> Destination:
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        raise ToolInputError("the URL is not valid") from None
    if parsed.scheme not in policy.allowed_schemes:
        raise ToolPermissionError(f"URL scheme {parsed.scheme!r} is not allowed")
    if parsed.userinfo:
        raise ToolPermissionError("credentials in a URL are not allowed")
    host = parsed.raw_host.decode("ascii").lower().rstrip(".")  # IDN names as punycode
    if not host:
        raise ToolInputError("the URL has no host")
    port = parsed.port or _DEFAULT_PORTS[parsed.scheme]
    if port not in policy.allowed_ports:
        raise ToolPermissionError(f"port {port} is not allowed")
    literal = _literal_ip(host)
    if literal is not None and is_blocked_address(literal):
        raise ToolPermissionError("destination address is not allowed")
    if not policy.allow_any_public_host and not host_allowed(host, policy.allowed_hosts):
        raise ToolPermissionError(f"host {host!r} is not on the allow-list")
    if literal is not None:
        addresses = [literal]
    else:
        try:
            addresses = await resolver(host, port)
        except OSError:
            raise ToolExecutionError(f"could not resolve host {host!r}", retryable=True) from None
    if not addresses:
        raise ToolExecutionError(f"host {host!r} has no address", retryable=True)
    if any(is_blocked_address(address) for address in addresses):
        raise ToolPermissionError("destination resolves to a non-public address")
    return Destination(parsed, host, port, addresses[0])
