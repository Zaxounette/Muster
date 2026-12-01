"""Change correlation: what changed, who changed it, and when.

Plugins that implement ``ChangeLog`` read administrative events (an IdP's
system log, an app's admin audit log) for a time window; the core keeps one
watermark per source, stores each event with the exact vendor JSON, and matches
events to grants by the groups and people they touched.

An event is the **likely cause** of a grant's current problem when it touched
the grant's group or person and happened shortly before the problem began (the
start of the current history period, or the finding's first sighting). This is
correlation, not proof; the UI and alerts say "likely".
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .connectors.base import RAW_LIMIT, World, cap_raw
from .connectors.plugin import ChangeEvent
from .db import get_db
from .models import ChangeEventRow, Finding, Grant, GrantPeriod, Risk, Watermark, utcnow
from .redaction import redact
from .security import Principal, require_permission
from .subjects import Subject
from .textkeys import email_key
from .timeutil import iso_z as _iso

log = logging.getLogger("muster.changes")
router = APIRouter(prefix="/api/v1", tags=["changes"])

FIRST_LOOKBACK = timedelta(days=7)
# How long before a problem began a change still counts as its likely cause.
CAUSE_BEFORE = timedelta(hours=6)
CAUSE_AFTER = timedelta(minutes=10)
RELATED_WINDOW = timedelta(days=30)
# A3: check the grants that a change touched again after these delays (the
# change can take time to reach the app). The hourly full pass stays the backstop.
RECHECK_AFTER = (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=60))
RECHECK_EVENT_LIMIT = 500




def event_id(tenant: str, source: str, external_id: str) -> str:
    return "ce-" + hashlib.sha256(f"{tenant}|{source}|{external_id}".encode()).hexdigest()[:24]


def _norm(values: Iterable[object]) -> list[str]:
    return sorted({email_key(v) for v in values if v})


def store_events(session: Session, tenant: str, source: str, events: list[ChangeEvent],
                 synthetic: bool = False) -> int:
    added = 0
    for event in events:
        eid = event_id(tenant, source, event.external_id)
        if session.get(ChangeEventRow, eid) is not None:
            continue  # sources may return an event twice across window edges
        session.add(ChangeEventRow(
            id=eid, tenant=tenant, source=source, external_id=event.external_id[:200],
            occurred_at=event.occurred_at, actor=(event.actor or "")[:320],
            action=event.action[:160], summary=event.summary or "",
            outcome=event.outcome, signal=event.signal, groups=json.dumps(_norm(event.groups)),
            people=json.dumps(_norm(event.people)),
            raw=redact(cap_raw(event.raw or ""), RAW_LIMIT + 200), synthetic=synthetic,
        ))
        added += 1
    return added


def _read_mark(mark: Watermark | None, default: datetime) -> tuple[datetime, str | None]:
    """(time, vendor cursor). A plain time, or {"at": time, "next": cursor} (A3)."""
    if mark is None:
        return default, None
    text = mark.cursor or ""
    try:
        if text.startswith("{"):
            data = json.loads(text)
            return datetime.fromisoformat(data["at"]), (str(data["next"]) if data.get("next") else None)
        return datetime.fromisoformat(text), None
    except (ValueError, KeyError, TypeError):
        return default, None


def ingest_changes(session: Session, world: World, tenant: str, now: datetime | None = None) -> dict[str, int]:
    """Read new events from every change source; advance each watermark on success.

    A source with `poll` (A3) is read by the vendor's own cursor; the time of
    its latest event is kept too, to start again when the cursor is lost.
    """
    sources = getattr(world, "change_sources", None)
    if not callable(sources):
        return {}
    now = now or utcnow()
    counts: dict[str, int] = {}
    for plugin_id, source in sources():
        key = f"changes:{plugin_id}"
        mark = session.get(Watermark, key)
        since, cursor = _read_mark(mark, now - FIRST_LOOKBACK)
        poll = getattr(source, "poll", None)
        try:
            if callable(poll):
                events, cursor = poll(cursor, since)
            else:
                events = source.changes(since, now)
        except Exception as exc:
            log.warning("change feed %s failed: %s", plugin_id, redact(str(exc)))
            counts[plugin_id] = -1
            continue
        counts[plugin_id] = store_events(session, tenant, plugin_id, events)
        if callable(poll):
            latest = max([since] + [e.occurred_at for e in events if e.occurred_at])
            value = json.dumps({"at": latest.isoformat(), "next": cursor})
        else:
            value = now.isoformat()
        if mark is None:
            session.add(Watermark(key=key, cursor=value))
        else:
            mark.cursor = value
            mark.updated_at = now
    return counts


def recheck_apps(session: Session, tenant: str, last_pass: datetime | None, now: datetime) -> set[str]:
    """A3: the apps of grants that a change touched, with a recheck due since the last pass.

    A recheck is due at each RECHECK_AFTER delay after the change. It is
    done by a pass that ran after that time, when the change was already
    stored; a change that arrives late is due at once.
    """
    if last_pass is None:
        return set()
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == tenant,
               ChangeEventRow.occurred_at > last_pass - RECHECK_AFTER[-1] - FIRST_LOOKBACK,
               ChangeEventRow.occurred_at <= now)
        .order_by(ChangeEventRow.occurred_at.desc())
        .limit(RECHECK_EVENT_LIMIT * 4)
    ).all()
    due = []
    for row in rows:
        stored_before = row.ingested_at is not None and row.ingested_at <= last_pass
        if any(row.occurred_at + d <= now and (row.occurred_at + d > last_pass or not stored_before)
               for d in RECHECK_AFTER):
            due.append(row)
    due = due[:RECHECK_EVENT_LIMIT]
    if not due:
        return set()
    grants = session.execute(
        select(Grant.app, Grant.group_name, Grant.person_email).where(Grant.tenant == tenant)
    ).all()
    apps: set[str] = set()
    for row in due:
        for app, group, email in grants:
            if app not in apps and group and touches(row, group, email):
                apps.add(app)
    return apps


# -- matching ---------------------------------------------------------------------


def _group_keys(group: str) -> set[str]:
    key = email_key(group)
    if not key:
        return set()
    return {key, key.split("@", 1)[0]}


def touches(row: ChangeEventRow, group: str, email: str | None) -> bool:
    groups = {g.split("@", 1)[0] for g in json.loads(row.groups or "[]")} | set(json.loads(row.groups or "[]"))
    people = set(json.loads(row.people or "[]"))
    group_hit = bool(_group_keys(group) & groups)
    person_hit = bool(email and email_key(email) in people)
    if group_hit and people:
        # A membership event for someone else in the same group is not about
        # this person, unless it changed the group itself for everyone.
        return person_hit
    return group_hit or (person_hit and not groups)


def problem_start(session: Session, grant: Subject) -> datetime | None:
    """When the grant's current problem began, or None if it is healthy.

    A risk has no grant periods and no grant finding, so it has no start here
    (the behaviour before the subject types were explicit).
    """
    if isinstance(grant, Risk) or grant.result == "conformant":
        return None
    period = session.scalars(
        select(GrantPeriod).where(GrantPeriod.grant_id == grant.id, GrantPeriod.ended_at.is_(None))
    ).first()
    starts = []
    if period is not None:
        # Walk back over consecutive non-conformant periods (transient → stuck).
        earliest = period.first_seen_at
        for older in session.scalars(
            select(GrantPeriod).where(GrantPeriod.grant_id == grant.id, GrantPeriod.ended_at.is_not(None))
            .order_by(GrantPeriod.first_seen_at.desc())
        ):
            if older.result == "conformant" or older.ended_at != earliest:
                break
            earliest = older.first_seen_at
        starts.append(earliest)
    finding = session.scalars(
        select(Finding).where(Finding.grant_id == grant.id, Finding.status != "closed")
        .order_by(Finding.first_seen)
    ).first()
    if finding is not None:
        starts.append(finding.first_seen)
    return min(starts) if starts else None


def related_changes(session: Session, grant: Subject, now: datetime | None = None,
                    limit: int = 25) -> list[dict[str, Any]]:
    now = now or utcnow()
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == grant.tenant, ChangeEventRow.occurred_at >= now - RELATED_WINDOW)
        .order_by(ChangeEventRow.occurred_at.desc())
    )
    start = problem_start(session, grant)
    out = []
    for row in rows:
        if not touches(row, grant.group_name, grant.person_email):
            continue
        likely = bool(start and start - CAUSE_BEFORE <= row.occurred_at <= start + CAUSE_AFTER)
        out.append(change_dict(row, likely))
        if len(out) >= limit:
            break
    return out


def change_dict(row: ChangeEventRow, likely_cause: bool = False) -> dict[str, Any]:
    return {
        "id": row.id,
        "source": row.source,
        "occurred_at": _iso(row.occurred_at),
        "actor": row.actor,
        "action": row.action,
        "summary": row.summary,
        "outcome": row.outcome,
        "groups": json.loads(row.groups or "[]"),
        "people": json.loads(row.people or "[]"),
        "raw": row.raw,
        "synthetic": row.synthetic,
        "likely_cause": likely_cause,
    }


def likely_cause_for(session: Session, grant: Subject) -> dict[str, Any] | None:
    return next((c for c in related_changes(session, grant) if c["likely_cause"]), None)


@router.get("/changes")
def list_changes(
    group: str | None = None,
    person: str | None = Query(None, description="person email"),
    source: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    stmt = select(ChangeEventRow).where(ChangeEventRow.tenant == settings.tenant)
    if source:
        stmt = stmt.where(ChangeEventRow.source == source)
    rows = []
    for row in db.scalars(stmt.order_by(ChangeEventRow.occurred_at.desc())):
        if group and not touches(row, group, person):
            continue
        if person and not group and email_key(person) not in json.loads(row.people or "[]"):
            continue
        rows.append(change_dict(row))
        if len(rows) >= limit:
            break
    return {"total": len(rows), "changes": rows}
