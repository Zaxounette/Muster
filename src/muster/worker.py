"""Scheduler-only process for split API/worker deployments.

Run with ``MUSTER_MODE=worker python -m muster.worker``.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from .api import get_spec
from .config import settings
from .connectors import collect_status_sources
from .db import get_session_factory, init_db
from .main import configure_logging
from .scheduler import status_loop, tier_intervals, tier_loop
from .service import reconcile
from .status import collect_status

log = logging.getLogger("muster.worker")


async def run() -> None:
    configure_logging()
    if settings.mode != "worker":
        log.warning("MUSTER_MODE=%s; the worker entrypoint is meant for MUSTER_MODE=worker", settings.mode)

    init_db()
    spec = get_spec()
    from .connector_store import effective_settings, world_for
    from .connectors import ConnectorError

    while True:
        _boot = get_session_factory()()
        try:
            eff = effective_settings(_boot)
            world = world_for(_boot)
            break
        except ConnectorError as exc:
            log.error("integrations are not usable yet (%s); add them in Settings > Integrations. "
                      "Next check in 60s.", exc)
        finally:
            _boot.close()
        await asyncio.sleep(60)

    status_sources = collect_status_sources(eff) if settings.status_enabled else []
    if status_sources:
        session = get_session_factory()()
        try:
            collect_status(session, status_sources)
        except Exception:
            log.exception("initial vendor status collection failed")
        finally:
            session.close()

    if world is None:
        log.info("no integration is enabled; add one in Settings > Integrations")
    if settings.run_on_startup and world is not None:
        session = get_session_factory()()
        try:
            summary = reconcile(session, spec, world, scope="full")
            log.info(
                "startup reconcile %s: %s grants", summary.run_id, summary.grants
            )
        except Exception:
            log.exception("startup reconcile failed; the next scheduled pass retries")
        finally:
            session.close()

    tasks: list[asyncio.Task[None]] = []
    if settings.scheduler_enabled:
        for scope, interval in tier_intervals():
            if interval > 0:
                tasks.append(asyncio.create_task(tier_loop(scope, interval, None)))
                log.info("tier %s every %ss", scope, interval)
        if status_sources and settings.status_interval_seconds > 0:
            tasks.append(
                asyncio.create_task(
                    status_loop(status_sources, settings.status_interval_seconds)
                )
            )
            log.info("vendor status every %ss", settings.status_interval_seconds)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    await stop.wait()
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
