"""Rate-limit-aware HTTP for connectors (v0.51.0).

One layer under each connector's HTTP client, so request code does not
change. It is generic: it reads standard rate-limit headers and knows no
vendor beyond the name it is given for budgets, metrics and messages.

- Retries 408, 429, 500, 502, 503, 504 and network errors, for reads only
  unless the connector allows a method that is safe to repeat: three attempts
  in all (#60, user decision 2026-11-24; AWS SDKs' "standard" mode). A
  refused or missing read (400, 401, 403, 404) is never retried: it answers
  the same on every try. Waits the server's own time when it gives one, else
  exponential backoff with full jitter. The next pass is the outer retry.
- Slows down before the limit: when less than 10% of the window is left,
  it pauses the vendor until the reset.
- Keeps to a request budget per vendor (a token bucket for this process).
- Never waits long: a wait over MAX_WAIT, or more than MAX_TOTAL for one
  request, stops with RateLimited, which says when calls are allowed again.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from ..bounded_http import BoundedTransport
from .base import ConnectorError

log = logging.getLogger("muster.connectors.http")

RETRY_STATUS = {408, 429, 500, 502, 503, 504}
NETWORK_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout,
                  httpx.PoolTimeout, httpx.RemoteProtocolError, httpx.ReadError)
MAX_ATTEMPTS = 3
BASE_SECONDS = 0.5
CAP_SECONDS = 8.0
MAX_WAIT = 30.0
MAX_TOTAL = 60.0
SLOWDOWN_SHARE = 0.10

# Requests per minute for this server; MUSTER_VENDOR_BUDGETS overrides, 0 = none.
DEFAULT_BUDGETS = {"okta": 300, "slack": 40, "workspace": 600, "gcp": 600}


class RateLimited(ConnectorError):
    """The vendor (or our own budget) does not allow a call now."""

    def __init__(self, vendor: str, seconds: float, why: str) -> None:
        self.vendor, self.seconds = vendor, seconds
        super().__init__(f"{vendor} rate limit ({why}): calls are allowed again in about {max(1, round(seconds))} s. "
                         "The next pass tries again.")


# -- metrics ----------------------------------------------------------------------------


class VendorStats:
    """Process counters for /metrics. Labels: vendor names and fixed words only."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: Counter[tuple[str, str]] = Counter()
        self.retries: Counter[tuple[str, str]] = Counter()
        self.waits: defaultdict[tuple[str, str], float] = defaultdict(float)  # seconds, not counts
        self.limited: Counter[str] = Counter()

    def request(self, vendor: str, status: str) -> None:
        with self.lock:
            self.requests[(vendor, status)] += 1

    def retry(self, vendor: str, reason: str) -> None:
        with self.lock:
            self.retries[(vendor, reason)] += 1

    def wait(self, vendor: str, cause: str, seconds: float) -> None:
        with self.lock:
            self.waits[(vendor, cause)] += seconds

    def stop(self, vendor: str) -> None:
        with self.lock:
            self.limited[vendor] += 1


STATS = VendorStats()


# -- budgets and pauses (shared by every client of a vendor in this process) -------------


class Budget:
    """A token bucket: `per_minute` requests, refilled continuously."""

    def __init__(self, per_minute: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate = per_minute / 60.0
        self.capacity = max(1.0, per_minute / 6.0)  # at most a 10-second burst
        self.tokens = self.capacity
        self.clock = clock
        self.at = clock()
        self.lock = threading.Lock()

    def take(self) -> float:
        """Take a token; return how long to wait for it (0 when one is free)."""
        with self.lock:
            now = self.clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.at) * self.rate)
            self.at = now
            self.tokens -= 1
            return 0.0 if self.tokens >= 0 else -self.tokens / self.rate

    def give_back(self) -> None:
        with self.lock:
            self.tokens = min(self.capacity, self.tokens + 1)


_budgets: dict[str, Budget | None] = {}
_pauses: dict[tuple[str, str], float] = {}
_registry_lock = threading.Lock()


def _pause_bucket(request: httpx.Request) -> str:
    """Rate-limit bucket for a request: host plus API resource prefix (when multi-segment)."""
    host = (request.url.host or "").lower()
    segments = [s for s in request.url.path.split("/") if s]
    if len(segments) >= 3 and segments[0] in ("api", "scim", "admin", "v1", "v2", "v3"):
        return f"{host}/{'/'.join(segments[:3])}"
    if len(segments) >= 2:
        return f"{host}/{'/'.join(segments[:2])}"
    return host


def parse_budgets(raw: str) -> dict[str, int]:
    budgets = dict(DEFAULT_BUDGETS)
    for part in (raw or "").replace(";", ",").split(","):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        try:
            budgets[name.strip().lower()] = max(0, int(value.strip()))
        except ValueError:
            log.warning("ignoring a vendor budget that is not a number: %s", name.strip())
    return budgets


def budget_for(vendor: str, clock: Callable[[], float] = time.monotonic) -> Budget | None:
    with _registry_lock:
        if vendor not in _budgets:
            from ..config import settings

            per_minute = parse_budgets(getattr(settings, "vendor_budgets", "")).get(vendor, 0)
            _budgets[vendor] = Budget(per_minute, clock) if per_minute > 0 else None
        return _budgets[vendor]


def reset_state() -> None:
    """Forget budgets and pauses (tests; or after MUSTER_VENDOR_BUDGETS changes)."""
    with _registry_lock:
        _budgets.clear()
        _pauses.clear()


# -- response bodies --------------------------------------------------------------------


def json_object(response: httpx.Response) -> dict[str, Any]:
    """The response body as a JSON object; ConnectorError when it is another JSON value."""
    data = response.json()
    if not isinstance(data, dict):
        raise ConnectorError(f"expected a JSON object in the response, got a JSON {type(data).__name__}")
    return data


def object_list(value: object, what: str) -> list[dict[str, Any]]:
    """A JSON array of objects (`what` names it in the error); ConnectorError otherwise."""
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ConnectorError(f"expected {what} to be a list of JSON objects")
    return value


# -- headers ----------------------------------------------------------------------------


def _header(headers: httpx.Headers, *names: str) -> str | None:
    for name in names:
        value: str | None = headers.get(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def server_wait(response: httpx.Response, wall: Callable[[], float] = time.time) -> float | None:
    """Seconds the server asks us to wait, from the standard headers, or None."""
    value = _header(response.headers, "retry-after")
    if value is not None:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(value).timestamp() - wall())
            except (TypeError, ValueError):
                pass
    value = _header(response.headers, "x-ratelimit-reset", "x-rate-limit-reset")
    if value is not None:
        try:
            number = float(value)
            # A Unix time (Okta, GitHub) or a number of seconds.
            return max(0.0, number - wall()) if number > 1_000_000_000 else max(0.0, number)
        except ValueError:
            pass
    value = _header(response.headers, "ratelimit-reset")
    if value is not None:
        try:
            return max(0.0, float(value))
        except ValueError:
            pass
    return None


def _window_left(response: httpx.Response) -> tuple[float, float] | None:
    remaining = _header(response.headers, "x-ratelimit-remaining", "x-rate-limit-remaining", "ratelimit-remaining")
    limit = _header(response.headers, "x-ratelimit-limit", "x-rate-limit-limit", "ratelimit-limit")
    try:
        return (float(remaining), float(limit.split(";")[0].split(",")[0])) if remaining and limit else None
    except ValueError:
        return None


# -- the transport ----------------------------------------------------------------------


class RetryTransport(httpx.BaseTransport):
    def __init__(
        self,
        inner: httpx.BaseTransport,
        vendor: str,
        *,
        methods: frozenset[str] = frozenset({"GET", "HEAD"}),
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self.inner, self.vendor, self.methods = inner, vendor, methods
        self.sleep, self.clock, self.wall, self.rand = sleep, clock, wall, rand

    # A wait that is too long stops the request (and is counted).
    def _wait(self, seconds: float, cause: str, spent: float, why: str) -> float:
        if seconds <= 0:
            return spent
        if seconds > MAX_WAIT or spent + seconds > MAX_TOTAL:
            STATS.stop(self.vendor)
            log.warning("vendor rate limit stop: vendor=%s cause=%s wait=%.1fs", self.vendor, cause, seconds)
            raise RateLimited(self.vendor, seconds, why)
        STATS.wait(self.vendor, cause, seconds)
        self.sleep(seconds)
        return spent + seconds

    def _before(self, spent: float, bucket: str = "") -> float:
        pause_key = (self.vendor, bucket)
        with _registry_lock:
            pause_until = _pauses.get(pause_key, 0.0)
        spent = self._wait(pause_until - self.clock(), "slowdown", spent, "the window is almost used")
        budget = budget_for(self.vendor, self.clock)
        if budget is not None:
            need = budget.take()
            if need > MAX_WAIT or spent + need > MAX_TOTAL:
                budget.give_back()
            spent = self._wait(need, "budget", spent, "the Muster budget for this vendor")
        return spent

    def _after(self, response: httpx.Response, bucket: str = "") -> None:
        left = _window_left(response)
        if left is None:
            return
        remaining, limit = left
        if limit > 0 and remaining < limit * SLOWDOWN_SHARE:
            wait = server_wait(response, self.wall)
            if wait:
                clamped = min(wait, MAX_WAIT)
                pause_key = (self.vendor, bucket)
                with _registry_lock:
                    _pauses[pause_key] = max(_pauses.get(pause_key, 0.0), self.clock() + clamped)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        retryable = request.method.upper() in self.methods
        bucket = _pause_bucket(request)
        spent = 0.0
        for attempt in range(1, MAX_ATTEMPTS + 1):
            spent = self._before(spent, bucket)
            last = attempt == MAX_ATTEMPTS or not retryable
            try:
                response = self.inner.handle_request(request)
            except NETWORK_ERRORS:
                STATS.request(self.vendor, "network")
                if last:
                    raise
                STATS.retry(self.vendor, "network")
                spent = self._wait(self._backoff(attempt), "backoff", spent, "the network failed")
                continue
            status = response.status_code
            STATS.request(self.vendor, f"{status // 100}xx")
            self._after(response, bucket)
            if status not in RETRY_STATUS:
                return response
            asked = server_wait(response, self.wall)
            if last:
                if status == 429:
                    response.close()
                    STATS.stop(self.vendor)
                    raise RateLimited(self.vendor, asked or 0.0, "too many requests")
                return response
            STATS.retry(self.vendor, str(status))
            wait = asked + self.rand() * 0.5 if asked is not None else self._backoff(attempt)
            response.close()
            spent = self._wait(wait, "server" if asked is not None else "backoff", spent,
                               "too many requests" if status == 429 else f"HTTP {status}")
        raise AssertionError("unreachable")  # pragma: no cover

    def _backoff(self, attempt: int) -> float:
        return self.rand() * min(CAP_SECONDS, BASE_SECONDS * 2.0 ** (attempt - 1))

    def close(self) -> None:
        self.inner.close()


def vendor_client(vendor: str, *, timeout: float, methods: frozenset[str] = frozenset({"GET", "HEAD"})) -> httpx.Client:
    """The HTTP client a connector uses for a vendor: retries, slowdown, budget, and DNS pin (#95)."""
    from ..outbound import pinned_transport

    return httpx.Client(
        timeout=timeout,
        transport=RetryTransport(BoundedTransport(pinned_transport()), vendor, methods=methods),
    )
