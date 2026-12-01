"""#93: Push-defers-poll freshness tracking for verified stateful pushes.

When Muster receives a verified push carrying object state (e.g. an event hook
or RFC 9967 SCIM SET), it records per-object freshness so fast/medium tier polls
defer re-polling that same object within the tier interval. The hourly full
reconcile is NEVER deferred and remains the SLA backstop.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .models import Watermark, utcnow
from .timeutil import iso_z, parse_instant


class PushStats:
    """In-process counters for push events and deferred polls."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.received: dict[str, int] = defaultdict(int)
        self.verified: dict[str, int] = defaultdict(int)
        self.rejected: dict[str, int] = defaultdict(int)
        self.polls_deferred: dict[str, int] = defaultdict(int)


PUSH_STATS = PushStats()


def watermark_key(app: str, object_key: str) -> str:
    """Deterministic <= 80-char Watermark primary key for (app, object_key)."""
    raw_key = f"push_obs:{app}:{object_key}"
    if len(raw_key) <= 80:
        return raw_key
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]
    prefix = f"push_obs:{app[:20]}:"
    return f"{prefix}{digest}"[:80]


def record_push_observation(
    session: Session,
    *,
    app: str,
    object_key: str,
    source: str,
    verified: bool,
    has_state: bool,
    event_id: str = "",
    raw: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Record a push observation; returns True iff it may defer tier polls.

    Only verified pushes that carry object state record freshness. Unverified
    pushes and hint-only ("something changed") pushes never defer polls.
    """
    with PUSH_STATS.lock:
        PUSH_STATS.received[source] += 1
        if not verified:
            PUSH_STATS.rejected[source] += 1
            return False
        PUSH_STATS.verified[source] += 1
    if not has_state:
        return False

    observed_at = now or utcnow()
    key = watermark_key(app, object_key)
    payload = json.dumps({
        "app": app,
        "object_key": object_key,
        "source": source,
        "observed_at": iso_z(observed_at),
        "observed_by": "push",
        "event_id": event_id,
        "raw": raw,
    })
    row = session.get(Watermark, key)
    if row is None:
        session.add(Watermark(key=key, cursor=payload, updated_at=observed_at))
    else:
        row.cursor = payload
        row.updated_at = observed_at
    session.flush()
    return True


def get_push_observation(session: Session, *, app: str, object_key: str) -> dict[str, Any] | None:
    """Return the recorded push observation for (app, object_key), or None."""
    row = session.get(Watermark, watermark_key(app, object_key))
    if row is None:
        return None
    try:
        data = json.loads(row.cursor)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def is_target_deferred(
    session: Session,
    *,
    scope: str,
    app: str,
    object_key: str,
    interval_seconds: int,
    now: datetime | None = None,
) -> bool:
    """Return True if a tier poll for (app, object_key) should be deferred.

    The hourly ``full`` reconcile is NEVER deferred.
    """
    if scope == "full" or interval_seconds <= 0:
        return False
    obs = get_push_observation(session, app=app, object_key=object_key)
    if obs is None or obs.get("observed_by") != "push":
        return False
    observed_at = parse_instant(obs.get("observed_at"))
    if observed_at is None:
        return False
    ref = now or utcnow()
    if (ref - observed_at).total_seconds() < interval_seconds:
        source = str(obs.get("source") or app)
        with PUSH_STATS.lock:
            PUSH_STATS.polls_deferred[source] += 1
        return True
    return False


def deferred_targets(
    session: Session,
    *,
    scope: str,
    targets: Iterable[tuple[str, str, str]],
    interval_seconds: int,
    now: datetime | None = None,
) -> set[tuple[str, str, str]]:
    """Return the subset of (app, path, group) targets deferred for ``scope``."""
    if scope == "full" or interval_seconds <= 0:
        return set()
    ref = now or utcnow()
    skipped: set[tuple[str, str, str]] = set()
    for app, path, group in targets:
        candidates = (f"{path}:{group}", group) if path else (group,)
        for obj_key in candidates:
            if is_target_deferred(
                session, scope=scope, app=app, object_key=obj_key,
                interval_seconds=interval_seconds, now=ref,
            ):
                skipped.add((app, path, group))
                break
    return skipped


def push_evidence(obs: dict[str, Any]) -> tuple[str, str | None]:
    """Format honest evidence string and raw payload from a push observation."""
    event_id = str(obs.get("event_id") or "push")
    observed_at = str(obs.get("observed_at") or "")
    raw = obs.get("raw")
    return f"event hook {event_id} at {observed_at}".strip(), raw if isinstance(raw, str) else None
