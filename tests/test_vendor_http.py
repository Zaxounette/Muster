"""Rate-limit-aware retries and per-vendor budgets (v0.51.0)."""

from __future__ import annotations

import email.utils

import httpx
import pytest

from muster.config import settings
from muster.connectors import http as vhttp
from muster.connectors.http import RateLimited, RetryTransport, server_wait


class Clock:
    """A fake clock: sleeping moves time on, nothing really waits."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.wall_now = 1_800_000_000.0
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds
        self.wall_now += seconds

    def clock(self) -> float:
        return self.now

    def wall(self) -> float:
        return self.wall_now


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(settings, "vendor_budgets", "testv=0")
    vhttp.reset_state()
    vhttp.STATS.__init__()
    yield
    vhttp.reset_state()


def client(responses, clock: Clock, *, vendor="testv", methods=frozenset({"GET", "HEAD"})):
    """A client whose server answers from the list, in order."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    transport = RetryTransport(httpx.MockTransport(handler), vendor, methods=methods, sleep=clock.sleep,
                               clock=clock.clock, wall=clock.wall, rand=lambda: 1.0)
    return httpx.Client(transport=transport), calls


def test_429_waits_the_server_time_then_retries():
    clock = Clock()
    c, calls = client([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"ok": True})], clock)
    assert c.get("https://api.example.com/x").json() == {"ok": True}
    assert len(calls) == 2 and clock.slept == [2.5]  # 2 s asked, plus up to 0.5 s of jitter
    assert vhttp.STATS.retries[("testv", "429")] == 1
    assert vhttp.STATS.waits[("testv", "server")] == pytest.approx(2.5)


def test_5xx_and_network_errors_back_off_exponentially():
    clock = Clock()
    c, calls = client([httpx.Response(503), httpx.ReadTimeout("slow"), httpx.Response(200)], clock)
    assert c.get("https://api.example.com/x").status_code == 200
    assert len(calls) == 3 and clock.slept == [0.5, 1.0]  # full jitter at its top (rand = 1)
    assert vhttp.STATS.retries[("testv", "network")] == 1


def test_three_attempts_in_all():
    # #60, user decision 2026-11-24: 3 attempts per request (the first and 2 retries).
    assert vhttp.MAX_ATTEMPTS == 3


def test_500_and_408_are_retried():
    for status in (500, 408):
        clock = Clock()
        c, calls = client([httpx.Response(status), httpx.Response(200)], clock)
        assert c.get("https://api.example.com/x").status_code == 200 and len(calls) == 2


def test_a_refused_or_missing_read_is_not_retried():
    # A permission or not-found answer is the same on every try: retrying only spends the budget.
    for status in (400, 401, 403, 404):
        clock = Clock()
        c, calls = client([httpx.Response(status), httpx.Response(200)], clock)
        assert c.get("https://api.example.com/x").status_code == status and len(calls) == 1


def test_a_long_server_wait_stops_at_once_and_says_when():
    clock = Clock()
    c, calls = client([httpx.Response(429, headers={"Retry-After": "120"})], clock)
    with pytest.raises(RateLimited) as caught:
        c.get("https://api.example.com/x")
    assert "about 120 s" in str(caught.value) and "next pass" in str(caught.value)
    assert len(calls) == 1 and clock.slept == []
    assert vhttp.STATS.limited["testv"] == 1


def test_429_on_every_attempt_stops_and_5xx_returns_the_last_response():
    clock = Clock()
    c, calls = client([httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(3)], clock)
    with pytest.raises(RateLimited):
        c.get("https://api.example.com/x")
    assert len(calls) == 3
    clock = Clock()
    c, calls = client([httpx.Response(503) for _ in range(3)], clock)
    assert c.get("https://api.example.com/x").status_code == 503 and len(calls) == 3
    # The last network error is the original error.
    clock = Clock()
    c, _ = client([httpx.ConnectError("down") for _ in range(3)], clock)
    with pytest.raises(httpx.ConnectError):
        c.get("https://api.example.com/x")


def test_writes_are_not_sent_again_unless_the_connector_allows_it():
    clock = Clock()
    c, calls = client([httpx.Response(503)], clock)
    assert c.post("https://api.example.com/x", content=b"{}").status_code == 503 and len(calls) == 1
    c, calls = client([httpx.Response(503), httpx.Response(200)], clock, methods=frozenset({"POST"}))
    assert c.post("https://api.example.com/x", content=b"{}").status_code == 200 and len(calls) == 2
    assert calls[1].content == b"{}"


def test_slow_down_when_the_window_is_almost_used():
    clock = Clock()
    near = {"x-rate-limit-limit": "100", "x-rate-limit-remaining": "5",
            "x-rate-limit-reset": str(int(clock.wall_now + 10))}
    c, _ = client([httpx.Response(200, headers=near), httpx.Response(200)], clock)
    c.get("https://api.example.com/a")
    c.get("https://api.example.com/b")
    assert clock.slept == [10.0]
    assert vhttp.STATS.waits[("testv", "slowdown")] == pytest.approx(10.0)


def test_the_budget_spaces_requests(monkeypatch):
    monkeypatch.setattr(settings, "vendor_budgets", "testv=60")  # 1 per second, a 10-request burst
    vhttp.reset_state()
    clock = Clock()
    c, _ = client([httpx.Response(200) for _ in range(12)], clock)
    for _ in range(12):
        c.get("https://api.example.com/x")
    assert clock.slept == [1.0, 1.0]
    assert vhttp.STATS.waits[("testv", "budget")] == pytest.approx(2.0)


def test_budgets_parse_with_defaults_and_overrides():
    budgets = vhttp.parse_budgets("okta=120, slack=0 ; bad=x")
    assert budgets["okta"] == 120 and budgets["slack"] == 0 and budgets["workspace"] == 600
    assert "bad" not in budgets


def test_server_wait_reads_the_standard_headers():
    wall = lambda: 1_800_000_000.0  # noqa: E731
    date = email.utils.formatdate(1_800_000_030.0, usegmt=True)
    cases = [({"Retry-After": "7"}, 7.0), ({"Retry-After": date}, 30.0),
             ({"X-Rate-Limit-Reset": "1800000045"}, 45.0), ({"x-ratelimit-reset": "12"}, 12.0),
             ({"RateLimit-Reset": "3"}, 3.0), ({}, None)]
    for headers, expected in cases:
        assert server_wait(httpx.Response(429, headers=headers), wall) == expected


def test_connectors_use_the_layer_by_default():
    from muster.connectors.okta import OktaConnector

    okta = OktaConnector("https://example.okta.com", "token")
    assert isinstance(okta._client._transport, RetryTransport)
    assert okta._client._transport.vendor == "okta"


def test_a_vendor_body_that_is_not_a_json_object_is_a_connector_error():
    from muster.connectors import ConnectorError

    assert vhttp.json_object(httpx.Response(200, json={"ok": True})) == {"ok": True}
    with pytest.raises(ConnectorError):
        vhttp.json_object(httpx.Response(200, json=[{"ok": True}]))


def test_a_vendor_list_must_hold_json_objects():
    from muster.connectors import ConnectorError

    assert vhttp.object_list([{"role": "roles/viewer"}], "bindings") == [{"role": "roles/viewer"}]
    for value in ({"role": "roles/viewer"}, ["roles/viewer"], None):
        with pytest.raises(ConnectorError):
            vhttp.object_list(value, "bindings")
