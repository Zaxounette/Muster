from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from sqlalchemy.orm import Session

from .config import settings
from .connectors import World
from .db import get_session_factory
from .models import VendorStatus
from .service import ReconcileSummary, reconcile
from .specstore import current_spec
from .staleness import run_watchdog
from .status import StatusSource, collect_status

log = logging.getLogger("muster.scheduler")


async def tier_loop(scope: str, interval_seconds: int, world: World | None) -> None:
    """One task per cadence tier. Each pass reads the live spec version.

    fast (2m):    push mappings, and the apps whose plugins ask for the fast tier
    medium (15m): GCP group grants and federation bindings
    full (6h):    everything, plus removal of grants no longer declared
    """
    factory = get_session_factory()
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            summary = await asyncio.to_thread(_run_once, scope, world, factory)
            if summary is not None:
                if summary.status == "skipped":
                    log.info("reconcile %s skipped: another pass is already running", scope)
                else:
                    log.info("reconcile %s (%s): %s grants, %s open findings",
                             summary.run_id, scope, summary.grants, summary.open_findings)
        except Exception:
            log.exception("scheduled %s reconcile failed", scope)


def _run_once(scope: str, world: World | None, factory: Callable[[], Session]) -> ReconcileSummary | None:
    session = factory()
    try:
        if world is None:
            # The dashboard can change connectors: rebuild when the config changes.
            from .connector_store import world_for

            world = world_for(session)
            if world is None:
                log.debug("reconcile %s skipped: no connector is enabled", scope)
                return None
        # A baseline published in the product applies from the next pass.
        try:
            summary = reconcile(session, current_spec(session), world, scope=scope)
        except Exception:
            session.rollback()
            raise
        finally:
            # Also after a failed pass: a dead connector fails passes, and
            # that must not look like "nothing changed".
            run_watchdog(session)
        return summary
    finally:
        session.close()


async def status_loop(sources: list[StatusSource], interval_seconds: int) -> None:
    """Poll vendor status pages. Read-only public endpoints, no credentials."""
    factory = get_session_factory()
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(_collect_once, sources, factory)
        except Exception:
            log.exception("scheduled status collection failed")


def _collect_once(sources: list[StatusSource], factory: Callable[[], Session]) -> list[VendorStatus] | None:
    session = factory()
    try:
        return collect_status(session, sources)
    finally:
        session.close()


def tier_intervals() -> list[tuple[str, int]]:
    return [
        ("fast", settings.tier_fast_seconds),
        ("medium", settings.tier_medium_seconds),
        ("full", settings.tier_full_seconds),
    ]
