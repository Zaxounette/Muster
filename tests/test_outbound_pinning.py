"""#7: an alert request connects to the address that was checked (no DNS rebinding).

Before, ``check_destination`` resolved the host and httpx resolved it again to
connect: a DNS answer that changed between the two (public, then
169.254.169.254) sent the alert, with its signature, to an internal address.
``PinnedBackend`` resolves once per connection, checks every address, and
connects to a checked address. TLS keeps the host name (SNI and the
certificate check) and the Host header does not change.
"""

from __future__ import annotations

import http.server
import socket
import threading

import httpcore
import pytest

from muster.config import settings
from muster.outbound import PinnedBackend, client


@pytest.fixture()
def prod(monkeypatch):
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", False)


class _Resolver:
    """getaddrinfo with fixed answers per host; counts the lookups of each name."""

    def __init__(self, monkeypatch, answers: dict[str, list[list[str]]]):
        self.answers = {host: list(rounds) for host, rounds in answers.items()}
        self.calls: dict[str, int] = {}
        self.real = socket.getaddrinfo
        monkeypatch.setattr(socket, "getaddrinfo", self)

    def __call__(self, host, port, *args, **kwargs):
        if host not in self.answers:
            return self.real(host, port, *args, **kwargs)  # IP literals from the connect
        self.calls[host] = self.calls.get(host, 0) + 1
        rounds = self.answers[host]
        ips = rounds.pop(0) if len(rounds) > 1 else rounds[0]
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (ip, port or 0, 0, 0) if ":" in ip else (ip, port or 0)) for ip in ips]


class _Stream(httpcore.NetworkStream):
    def __init__(self, record):
        self.record = record

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.record["server_hostname"] = server_hostname
        raise httpcore.ConnectError("stop after the TLS start")  # the test needs no real TLS

    def read(self, max_bytes, timeout=None):
        return b""

    def write(self, buffer, timeout=None):
        pass

    def close(self):
        pass


class _Recorder(httpcore.NetworkBackend):
    """The inner backend: records where the connection goes."""

    def __init__(self):
        self.record: dict[str, object] = {}

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.record["host"] = host
        self.record["port"] = port
        return _Stream(self.record)


def _pool(inner):
    return httpcore.ConnectionPool(network_backend=PinnedBackend(inner))


def test_the_connection_goes_to_the_checked_address_and_tls_keeps_the_name(prod, monkeypatch):
    resolver = _Resolver(monkeypatch, {"hook.example.com": [["93.184.216.34"]]})
    inner = _Recorder()
    with pytest.raises(httpcore.ConnectError):
        _pool(inner).request("POST", "https://hook.example.com/hook")
    assert inner.record == {"host": "93.184.216.34", "port": 443, "server_hostname": "hook.example.com"}
    assert resolver.calls == {"hook.example.com": 1}


def test_a_rebound_answer_is_refused_before_any_connection(prod, monkeypatch):
    # The setting check saw a public address; the connection's own lookup gets the metadata address.
    _Resolver(monkeypatch, {"hook.example.com": [["93.184.216.34"], ["169.254.169.254"]]})
    socket.getaddrinfo("hook.example.com", None)  # the earlier check
    inner = _Recorder()
    with pytest.raises(httpcore.ConnectError, match="private or internal"):
        _pool(inner).request("POST", "https://hook.example.com/hook")
    assert inner.record == {}  # nothing connected


@pytest.mark.parametrize("answer", [["93.184.216.34", "10.0.0.5"], ["::ffff:127.0.0.1"], ["64:ff9b::a9fe:a9fe"],
                                    ["fe80::1"]])
def test_one_internal_address_in_the_answer_refuses_the_host(prod, monkeypatch, answer):
    _Resolver(monkeypatch, {"hook.example.com": [answer]})
    inner = _Recorder()
    with pytest.raises(httpcore.ConnectError, match="private or internal"):
        _pool(inner).request("POST", "https://hook.example.com/hook")
    assert inner.record == {}


def test_an_ip_literal_is_checked_too(prod):
    inner = _Recorder()
    with pytest.raises(httpcore.ConnectError, match="private or internal"):
        _pool(inner).request("POST", "https://169.254.169.254/latest")
    assert inner.record == {}


def test_a_name_that_does_not_resolve_fails_as_a_connection_error(prod, monkeypatch):
    _Resolver(monkeypatch, {"hook.example.com": [[]]})
    with pytest.raises(httpcore.ConnectError, match="does not resolve"):
        _pool(_Recorder()).request("POST", "https://hook.example.com/hook")


class _Hook(http.server.BaseHTTPRequestHandler):
    seen: list[tuple[str, str | None]] = []

    def do_POST(self):  # noqa: N802 - the stdlib's name
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        _Hook.seen.append((self.path, self.headers.get("Host")))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture()
def hook_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Hook)
    _Hook.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_a_real_request_connects_to_the_pinned_address_with_the_host_header_kept(monkeypatch, hook_server):
    # Private addresses allowed (MUSTER_ALLOW_PRIVATE_DESTINATIONS): the pin still applies.
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", True)
    resolver = _Resolver(monkeypatch, {"hook.internal.test": [["127.0.0.1"]]})
    with client(timeout=5) as c:
        response = c.post(f"http://hook.internal.test:{hook_server}/hook", content=b"{}")
    assert response.status_code == 204
    assert _Hook.seen == [("/hook", f"hook.internal.test:{hook_server}")]
    assert resolver.calls == {"hook.internal.test": 1}
