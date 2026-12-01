"""Q2: where Muster may send a request that an admin configured (SSRF guard).

Webhook URLs and connector addresses come from people with admin rights, but
not every admin may reach the deployment's internal network (cloud metadata,
the database, other services). A destination must resolve to public
addresses only. `MUSTER_ALLOW_PRIVATE_DESTINATIONS=true` turns this off for a
deployment that sends to an internal endpoint on purpose; MUSTER_ENV=dev allows
private addresses too.

The check runs when the setting is saved and before each alert is sent. #7:
alert requests also go through ``PinnedBackend``, which resolves the name once
per connection, checks every address, and connects to a checked address. A
DNS answer that changes between the check and the request (DNS rebinding)
cannot send the request to an internal address. TLS keeps the host name (SNI
and the certificate check), and the Host header does not change.

Limit: with an egress proxy (HTTPS_PROXY), the proxy resolves the name, so the
pin does not apply; the proxy must refuse internal addresses itself.
"""

from __future__ import annotations

import ipaddress
import socket
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any

import httpcore
import httpx

from .bounded_http import BoundedTransport
from .config import settings


class DestinationError(ValueError):
    """The destination is not allowed; the message is safe to show."""


Address = ipaddress.IPv4Address | ipaddress.IPv6Address


_DNS_TIMEOUT_SECONDS = 5.0
_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="muster-dns")


def _addresses(host: str, *, timeout: float = _DNS_TIMEOUT_SECONDS) -> list[Address]:
    try:
        return [ipaddress.ip_address(host.strip("[]"))]
    except ValueError:
        pass
    future = _DNS_EXECUTOR.submit(socket.getaddrinfo, host, None)
    try:
        infos = future.result(timeout=timeout)
    except (OSError, FuturesTimeoutError):
        future.cancel()
        return []  # does not resolve or timed out: the request fails on its own
    out: list[Address] = []
    for info in infos:
        literal = info[4][0]
        if not isinstance(literal, str):
            continue  # not an IP socket address (AF_INET / AF_INET6 give a str)
        try:
            out.append(ipaddress.ip_address(literal.split("%")[0]))
        except ValueError:
            continue
    return out


# NAT64: RFC 6052 well-known prefix (64:ff9b::/96) and RFC 8215 local-use prefix (64:ff9b:1::/48).
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _is_public(address: Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        # Block IPv6 transition/translation mechanisms that can tunnel or alias internal IPv4.
        if address in _NAT64_LOCAL or address.sixtofour is not None or address.teredo is not None:
            return False
        embedded = address.ipv4_mapped or (
            ipaddress.IPv4Address(int(address) & 0xFFFFFFFF) if address in _NAT64 else None)
        if embedded is not None:
            return embedded.is_global
    return address.is_global


def private_allowed() -> bool:
    return settings.allow_private_destinations or settings.env == "dev"


def check_destination(url: str, *, require_https: bool = False) -> str:
    """The URL, or DestinationError when its host is a private, loopback or link-local address."""
    # #38: parse with the client's own parser (httpx), so the checked host is the one it connects to.
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        raise DestinationError("the address is not a valid URL") from None
    if require_https and not private_allowed():
        if parsed.scheme != "https":
            raise DestinationError("the address must start with https://")
    elif parsed.scheme not in ("http", "https"):
        raise DestinationError("the address must start with https:// or http://")
    host = parsed.host
    if not host:
        raise DestinationError("the address has no host")
    if private_allowed():
        return url
    for address in _addresses(host):
        if not _is_public(address):
            raise DestinationError(
                f"{host} is a private or internal address; Muster sends only to public addresses "
                "(set MUSTER_ALLOW_PRIVATE_DESTINATIONS=true to allow it)")
    return url


class PinnedBackend(httpcore.NetworkBackend):
    """#7: resolve once, check every address, connect to a checked address.

    httpcore gives ``connect_tcp`` the URL's host; this backend connects the
    socket to an address it checked itself, so a second DNS answer is never
    used. httpcore starts TLS with the URL's host as the server name, so SNI
    and the certificate check stay on the host name.
    """

    def __init__(self, inner: httpcore.NetworkBackend | None = None) -> None:
        self.inner = inner or httpcore.SyncBackend()

    def connect_tcp(self, host: str, port: int, timeout: float | None = None,
                    local_address: str | None = None, socket_options: Any = None) -> httpcore.NetworkStream:
        addresses = list(dict.fromkeys(_addresses(host)))  # one lookup; order kept, duplicates out
        if not addresses:
            raise httpcore.ConnectError(f"{host} does not resolve")
        if not private_allowed():
            for address in addresses:
                if not _is_public(address):
                    raise httpcore.ConnectError(
                        f"{host} resolves to a private or internal address; Muster sends only to public addresses")
        last: Exception | None = None
        for address in addresses:
            try:
                return self.inner.connect_tcp(str(address), port, timeout=timeout,
                                              local_address=local_address, socket_options=socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last = exc  # try the next checked address, as the system resolver would
        raise last or httpcore.ConnectError(f"{host}: no address answered")

    def connect_unix_socket(self, path: str, timeout: float | None = None,
                            socket_options: Any = None) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("Muster does not send to a Unix socket")

    def sleep(self, seconds: float) -> None:
        self.inner.sleep(seconds)


def pinned_transport() -> httpx.HTTPTransport:
    """An httpx transport whose connections go through ``PinnedBackend``."""
    transport = httpx.HTTPTransport()
    pool = transport._pool
    if not hasattr(pool, "_network_backend"):  # httpcore changed: fail closed, never send unpinned
        raise RuntimeError("httpcore has no _network_backend: the DNS pin (#7) cannot be set")
    pool._network_backend = PinnedBackend()
    return transport


def client(**kwargs: Any) -> httpx.Client:
    """An httpx.Client for an address that an admin configured: size limit (#42) and DNS pin (#7)."""
    return httpx.Client(transport=BoundedTransport(pinned_transport()), **kwargs)
