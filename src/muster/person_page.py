"""M8 (P5): the person page. What access this person should have, whether it
arrived and how long that took, and the open risks on their accounts.

Core only: grants, risks and history periods. Arrival is C5's rule: the
start of the first conformant history period. For a mover or a leaver the
clock starts at the lifecycle change (lifecycle_since); otherwise at the
first period (the first time the system expected the access).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .api_queries import get_spec
from .config import settings
from .history import history_since, periods_for
from .models import DirectoryAccount, Finding, Grant, Risk, sla_minutes_for
from .textkeys import email_key
from .timeutil import iso_z as _iso
from .timeutil import parse_instant
from .titles import human_age

OPEN = ("open", "acknowledged")


def _hire_dates(db: Session, emails: set[str], attribute: str) -> dict[str, tuple[datetime, str]]:
    """Hire date and its precision ("day" for a date alone, else "time") per email, from the IdP account."""
    if not attribute or not emails:
        return {}
    out: dict[str, tuple[datetime, str]] = {}
    rows = db.scalars(select(DirectoryAccount).where(
        DirectoryAccount.tenant == settings.tenant, DirectoryAccount.app == "idp"))
    for account in rows:
        email = email_key(account.email)
        if email not in emails:
            continue
        try:
            pairs = json.loads(account.attributes or "[]")
        except ValueError:
            continue
        for name, value in pairs:
            if str(name) == attribute:
                when = parse_instant(value)
                if when is not None:
                    out[email] = (when, "day" if len(str(value).strip()) == 10 else "time")
    return out




def person_story(db: Session, person_id: str | None) -> dict[str, Any]:
    if not person_id:
        return {"lifecycle_since": None, "access": [], "risks": []}
    grants = db.scalars(select(Grant).where(Grant.tenant == settings.tenant, Grant.person_id == person_id)).all()
    history = periods_for(db, [g.id for g in grants])
    started = history_since(db, settings.tenant)
    open_by_grant: dict[str, Finding] = {}
    if grants:
        for f in db.scalars(select(Finding).where(Finding.grant_id.in_([g.id for g in grants]),
                                                  Finding.status.in_(OPEN))):
            if f.grant_id is not None:
                open_by_grant.setdefault(f.grant_id, f)

    # C5's hire date, when the directory has it, starts the clock of an active person's access.
    emails = {email_key(g.person_email) for g in grants if g.person_email}
    hires = _hire_dates(db, emails, settings.hire_date_attribute)
    spec = get_spec(db)

    access = []
    for g in sorted(grants, key=lambda x: (x.result == "conformant", x.app, x.group_name)):
        periods = history.get(g.id, [])
        clock, from_first_check = (periods[0].first_seen_at if periods else None), True
        hire = hires.get(email_key(g.person_email))
        if g.lifecycle in ("mover", "leaver") and g.lifecycle_since is not None:
            clock, from_first_check = g.lifecycle_since, False
        elif hire is not None:
            clock, from_first_check = hire[0], False
        arrived = None
        if g.result == "conformant":
            # The period that is conformant now began after the last bad one: it arrived then.
            arrived = periods[-1] if periods and periods[-1].result == "conformant" else None
            for prev in reversed(periods[:-1]):
                if prev.result != "conformant":
                    break
                arrived = prev
        arrived_at = None
        if arrived is not None:
            arrived_at = max(arrived.first_seen_at, clock) if clock else arrived.first_seen_at
        # Already there at the first check, before the clock started: when it arrived is not known.
        at_first_check = bool(arrived is not None and periods and periods[0] is arrived
                              and (from_first_check or clock is None or clock < arrived.first_seen_at))
        before_history = bool(arrived is not None and started is not None and periods
                              and periods[0] is arrived and arrived.first_seen_at <= started)
        minutes = None
        if arrived_at is not None and clock is not None and not at_first_check and not before_history:
            minutes = max(0, int((arrived_at - clock).total_seconds() // 60))
        finding = open_by_grant.get(g.id)
        overdue_minutes = None
        if g.result == "drifted" and g.phase == "stuck" and finding is not None and finding.age_minutes is not None:
            sla = sla_minutes_for(g.lifecycle, spec)
            overdue_minutes = max(0, finding.age_minutes - sla) if sla else finding.age_minutes
        access.append({
            "grant_id": g.id, "app": g.app, "group": g.group_name, "lifecycle": g.lifecycle,
            "result": g.result, "phase": g.phase,
            "overdue_minutes": overdue_minutes,
            "arrived_at": _iso(arrived_at),
            "minutes": minutes, "took": human_age(minutes) if minutes is not None else None,
            "arrived_before_history": before_history or at_first_check,
            "issue_id": (finding.group_id or f"f-{finding.id}") if finding else None,
        })

    risks = []
    rows = db.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id).where(
        Risk.tenant == settings.tenant, Risk.person_id == person_id, Finding.status.in_(OPEN))).all()
    for f, r in sorted(rows, key=lambda fr: fr[0].first_seen):
        risks.append({
            "finding_id": f.id, "issue_id": f.group_id or f"f-{f.id}", "app": r.app, "label": r.label,
            "step": f.hop_name, "severity": f.severity, "first_seen": _iso(f.first_seen),
        })
    since = max((g.lifecycle_since for g in grants
                 if g.lifecycle in ("mover", "leaver") and g.lifecycle_since), default=None)
    return {"lifecycle_since": _iso(since), "access": access, "risks": risks}
