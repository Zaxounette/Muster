"""Vendor outages in grant history.

A vendor incident matters to history only when it had an effect on our reads:

- impact: a step's read failed (``proof_limit = read_failed``) and that failure
  began inside an incident window for the same app. The period that the failure
  opened is tagged. ``outage`` when the failed read is the only problem (shown
  as the less critical "Vendor outage" outcome), ``partial`` when a real
  failure stands beside it (the outcome stays as it is, with a note).
- no impact: every read succeeded during the incident. History is not touched.

A failed read already changes the structural state, so the outage is its own
period: it interrupts the surrounding periods rather than annotating them.
Tagging is metadata: it never changes the state hash, a finding, an alert or
coverage. It runs after each pass and after each status poll, so an incident
that a status page posts late still tags the period afterwards.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .connectors.base import NON_VERDICT_KINDS
from .models import GrantPeriod, VendorIncident, utcnow
from .timeutil import iso_z

# Status pages lag: a read can fail some minutes before the vendor posts.
LEAD = timedelta(minutes=30)
# How far back to look for periods that are not tagged yet.
LOOKBACK = timedelta(days=30)

# Evidence text of the evaluator's failed-read step, for periods stored before
# hops carried proof_limit.
_LEGACY_FAILED = "connector error; no statement about actual access"


def _failed_read(hop: dict[str, Any]) -> bool:
    return hop.get("proof_limit") == "read_failed" or (
        hop.get("status") == "unk" and hop.get("evidence") == _LEGACY_FAILED
    )


def effect_of(hops: list[dict[str, Any]]) -> str | None:
    """None (no failed read), "outage" (only failed reads) or "partial"."""
    failing = [
        h for h in hops
        if h.get("kind") not in NON_VERDICT_KINDS and not h.get("gap") and h.get("status") in ("drift", "warn", "unk")
    ]
    failed = [h for h in failing if _failed_read(h)]
    if not failed:
        return None
    return "outage" if len(failed) == len(failing) else "partial"


def _window(incident: VendorIncident, now: datetime) -> tuple[datetime, datetime] | None:
    if incident.started_at is None:
        return None
    if incident.resolved_at is not None:
        end = incident.resolved_at
    elif incident.state == "active":
        end = now
    else:
        # Resolved without a time: the last update is the best bound we have.
        end = incident.updated_at or incident.last_seen or incident.started_at
    return incident.started_at - LEAD, end


def snapshot(incident: VendorIncident) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return iso_z(value)

    return {
        "incident_id": incident.id, "app": incident.app, "title": incident.title,
        "impact": incident.impact, "state": incident.state, "url": incident.url,
        "started_at": iso(incident.started_at), "resolved_at": iso(incident.resolved_at),
    }


def attribute_outages(session: Session, tenant: str, now: datetime | None = None) -> int:
    """Tag periods whose failed read began during a vendor incident. Returns new tags."""
    now = now or utcnow()
    incidents: dict[str, list[tuple[datetime, datetime, VendorIncident]]] = {}
    for incident in session.scalars(select(VendorIncident).order_by(VendorIncident.started_at)):
        window = _window(incident, now)
        if window is not None:
            incidents.setdefault(incident.app, []).append((*window, incident))
    if not incidents:
        return 0
    by_id = {inc.id: inc for rows in incidents.values() for _s, _e, inc in rows}

    tagged = 0
    periods = session.scalars(
        select(GrantPeriod).where(
            GrantPeriod.tenant == tenant,
            GrantPeriod.app.in_(list(incidents)),
            (GrantPeriod.ended_at.is_(None)) | (GrantPeriod.ended_at >= now - LOOKBACK),
        )
    )
    for period in periods:
        if period.outage_effect:
            # Keep the snapshot current (a resolution time arrives later), but
            # never rewrite generated history.
            if not period.synthetic and period.outage:
                ref = json.loads(period.outage).get("incident_id")
                if ref in by_id:
                    fresh = json.dumps(snapshot(by_id[ref]))
                    if fresh != period.outage:
                        period.outage = fresh
            continue
        effect = effect_of(json.loads(period.hops or "[]"))
        if effect is None:
            continue
        # The failure began when the period began: blame only an incident that
        # was under way (or about to be posted) at that moment.
        match = next(
            (inc for start, end, inc in incidents[period.app] if start <= period.first_seen_at <= end),
            None,
        )
        if match is None:
            continue
        period.outage_effect = effect
        period.outage = json.dumps(snapshot(match))
        tagged += 1
    session.flush()
    return tagged
