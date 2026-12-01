"""Shared helpers for plugin self tests (``test_read``).

A test read is a handful of single-page, read-only calls. These helpers turn
the usual HTTP outcomes into honest check states: a 402/403 is a coverage gap
("unavailable"), not a broken connector; a 401 or a timeout is an error.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .base import ConnectorError
from .plugin import TestCheck


class CoverageGap(ConnectorError):
    """Raised by a check when the plan or permissions do not cover a surface."""


def run_check(name: str, capability: str | None, fn: Callable[[], str]) -> TestCheck:
    """Run one bounded read. ``fn`` returns the success detail."""
    try:
        return TestCheck(name, "ok", fn(), capability)
    except CoverageGap as exc:
        return TestCheck(name, "unavailable", str(exc), capability)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 401:
            return TestCheck(name, "error", "credential rejected (401)", capability)
        if code == 402:
            return TestCheck(name, "unavailable", "not included in the current plan (402)", capability)
        if code == 403:
            return TestCheck(name, "unavailable", "permission or scope missing (403)", capability)
        if code == 404:
            return TestCheck(name, "error", "not found (404); check the configured ids", capability)
        if code == 429:
            return TestCheck(name, "error", "rate limited (429); retry later", capability)
        return TestCheck(name, "error", f"HTTP {code}", capability)
    except httpx.TimeoutException:
        return TestCheck(name, "error", "timed out", capability)
    except httpx.HTTPError as exc:
        return TestCheck(name, "error", f"network error: {type(exc).__name__}", capability)
    except Exception as exc:
        return TestCheck(name, "error", f"{type(exc).__name__}: {exc}"[:300], capability)


def skipped(name: str, capability: str | None, reason: str) -> TestCheck:
    return TestCheck(name, "skipped", reason, capability)
