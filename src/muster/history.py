"""Change-only grant history.

Every reconcile pass confirms or changes each grant's state. A period is one
stretch of unchanged state: the pass that first saw it, the pass that last
confirmed it, how many passes confirmed it, and what changed when it began.

What counts as a change is the *structural* state: result, phase, region,
verification, expected/actual, and each hop's kind, status and cause. Free
text such as evidence strings is left out of the comparison on purpose: a real
connector writes read times into evidence ("directory read 10:20Z"), and
comparing those would turn every pass into a "change". The text is kept in the
period's hop snapshot as it was first observed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.orm import Session

from .connectors.base import RAW_LIMIT
from .models import Grant, GrantPeriod, utcnow
from .redaction import redact
from .timeutil import iso_z as _iso


class _Hop(Protocol):
    """A step as history reads it: a stored HopState or a pass's HopResult."""

    @property
    def kind(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def status(self) -> str: ...
    @property
    def detail(self) -> str: ...
    @property
    def evidence(self) -> str: ...
    @property
    def note(self) -> str | None: ...
    @property
    def caused_by(self) -> str | None: ...
    @property
    def raw(self) -> str | None: ...


def _structure(grant: Grant, hops: Iterable[_Hop]) -> dict[str, Any]:
    return {
        "result": grant.result,
        "phase": grant.phase,
        "region": grant.region,
        "verification": grant.verification,
        "expected": grant.expected,
        "actual": grant.actual,
        "hops": [[h.kind, h.status, h.caused_by] for h in hops],
    }


def state_hash(structure: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest()


def _diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    changes = []
    for key in ("result", "phase", "region", "verification", "expected", "actual"):
        if before.get(key) != after.get(key):
            changes.append({"field": key, "from": before.get(key), "to": after.get(key)})
    old_hops = {kind: (status, cause) for kind, status, cause in before.get("hops", [])}
    new_hops = {kind: (status, cause) for kind, status, cause in after.get("hops", [])}
    for kind in sorted(old_hops.keys() | new_hops.keys()):
        old, new = old_hops.get(kind), new_hops.get(kind)
        if old != new:
            changes.append({
                "field": f"hop:{kind}",
                "from": old[0] if old else None,
                "to": new[0] if new else None,
            })
    return changes


def _snapshot(hops: Iterable[_Hop]) -> list[dict[str, Any]]:
    return [
        {
            "kind": h.kind, "name": h.name, "status": h.status, "detail": h.detail,
            "evidence": h.evidence, "note": h.note, "caused_by": h.caused_by,
            "gap": getattr(h, "gap", None), "proof_limit": getattr(h, "proof_limit", None),
            # The response as first observed: the evidence of this period.
            "raw": redact(h.raw, RAW_LIMIT) if h.raw else None,
        }
        for h in hops
    ]


class HistoryRecorder:
    """Per-pass recorder: loads open periods once, then confirms or changes them."""

    def __init__(self, session: Session, tenant: str, run_id: str, now: datetime) -> None:
        self.session = session
        self.tenant = tenant
        self.run_id = run_id
        self.now = now
        self.open: dict[str, GrantPeriod] = {
            p.grant_id: p
            for p in session.scalars(
                select(GrantPeriod).where(GrantPeriod.tenant == tenant, GrantPeriod.ended_at.is_(None))
            )
        }

    def observe(self, grant: Grant, hops: Iterable[_Hop]) -> None:
        hops = list(hops)
        structure = _structure(grant, hops)
        digest = state_hash(structure)
        current = self.open.get(grant.id)
        if current is not None and current.state_hash == digest:
            current.last_confirmed_at = self.now
            current.last_run_id = self.run_id
            current.runs += 1
            return

        changes: list[dict[str, Any]] = []
        if current is not None:
            current.ended_at = self.now
            current.end_reason = "changed"
            previous = json.loads(current.hops)
            changes = _diff(
                {
                    "result": current.result, "phase": current.phase, "region": current.region,
                    "verification": current.verification, "expected": current.expected,
                    "actual": current.actual,
                    "hops": [[h["kind"], h["status"], h.get("caused_by")] for h in previous],
                },
                structure,
            )
        period = GrantPeriod(
            tenant=self.tenant, grant_id=grant.id, person_id=grant.person_id,
            baseline_id=grant.baseline_id, app=grant.app, state_hash=digest,
            result=grant.result, phase=grant.phase, region=grant.region,
            verification=grant.verification, expected=grant.expected, actual=grant.actual,
            hops=json.dumps(_snapshot(hops)), changes=json.dumps(changes),
            first_seen_at=self.now, last_confirmed_at=self.now,
            first_run_id=self.run_id, last_run_id=self.run_id, runs=1,
        )
        self.session.add(period)
        self.open[grant.id] = period

    def withdraw(self, grant_ids: Iterable[str]) -> None:
        """Close the open period of grants the spec or directory no longer expects."""
        for grant_id in grant_ids:
            current = self.open.pop(grant_id, None)
            if current is not None:
                current.ended_at = self.now
                current.end_reason = "withdrawn"


def prune(session: Session, tenant: str, retention_days: int, now: datetime) -> int:
    if retention_days <= 0:
        return 0
    cutoff = now - timedelta(days=retention_days)
    result = session.execute(
        delete(GrantPeriod).where(
            GrantPeriod.tenant == tenant,
            GrantPeriod.ended_at.is_not(None),
            GrantPeriod.ended_at < cutoff,
        )
    )
    return (result.rowcount or 0) if isinstance(result, CursorResult) else 0




def _human(seconds: int) -> str:
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h" if hours else f"{days}d"


def period_dict(period: GrantPeriod, *, with_hops: bool = False, now: datetime | None = None) -> dict[str, Any]:
    # An ended period lasted until the next state began; an open one has lasted
    # until now so far ("ongoing").
    end = period.ended_at or now or utcnow()
    seconds = max(0, int((end - period.first_seen_at).total_seconds()))
    data = {
        "duration_seconds": seconds,
        "duration": _human(seconds),
        "ongoing": period.ended_at is None,
        "id": period.id,
        "result": period.result,
        "phase": period.phase,
        "region": period.region,
        "verification": period.verification,
        "expected": period.expected,
        "actual": period.actual,
        "first_seen_at": _iso(period.first_seen_at),
        "last_confirmed_at": _iso(period.last_confirmed_at),
        "ended_at": _iso(period.ended_at),
        "end_reason": period.end_reason,
        "first_run_id": period.first_run_id,
        "last_run_id": period.last_run_id,
        "runs": period.runs,
        "changes": json.loads(period.changes or "[]"),
        "synthetic": bool(period.synthetic),
        # "outage" is a less critical outcome than the result: the access chain
        # was not proven broken, the vendor could not be read during an incident.
        "outcome": "outage" if period.outage_effect == "outage" else period.result,
        "outage_effect": period.outage_effect,
        "outage": json.loads(period.outage) if period.outage else None,
    }
    if with_hops:
        data["hops"] = json.loads(period.hops or "[]")
    return data


def periods_for(
    session: Session,
    grant_ids: list[str],
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, list[GrantPeriod]]:
    """Periods per grant, oldest first, optionally only those overlapping a window."""
    if not grant_ids:
        return {}
    stmt = select(GrantPeriod).where(GrantPeriod.grant_id.in_(grant_ids))
    if until is not None:
        stmt = stmt.where(GrantPeriod.first_seen_at <= until)
    if since is not None:
        stmt = stmt.where((GrantPeriod.ended_at.is_(None)) | (GrantPeriod.ended_at >= since))
    out: dict[str, list[GrantPeriod]] = {}
    for period in session.scalars(stmt.order_by(GrantPeriod.first_seen_at, GrantPeriod.id)):
        out.setdefault(period.grant_id, []).append(period)
    return out


def history_since(session: Session, tenant: str) -> datetime | None:
    return session.scalar(
        select(GrantPeriod.first_seen_at)
        .where(GrantPeriod.tenant == tenant)
        .order_by(GrantPeriod.first_seen_at)
        .limit(1)
    )
