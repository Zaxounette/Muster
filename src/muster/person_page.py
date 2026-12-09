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
from .models import NO_BASELINE, DirectoryAccount, Finding, Grant, Risk, sla_minutes_for
from .textkeys import email_key
from .timeutil import iso_z as _iso
from .timeutil import parse_instant
from .titles import human_age, tool_name

OPEN = ("open", "acknowledged")
_IDP = "idp"

_CANONICAL_ATTRS: dict[str, str] = {
    "department": "department",
    "dept": "department",
    "title": "title",
    "jobtitle": "title",
    "manager": "manager",
    "managerid": "manager",
    "manageremail": "manager",
    "workertype": "workerType",
    "employeetype": "workerType",
    "location": "location",
    "office": "location",
    "hiredate": "hireDate",
    "startdate": "hireDate",
    "ou": "ou",
    "orgunit": "ou",
    "orgunitpath": "ou",
    "2sv": "twoStepEnrolled",
    "2svenrolled": "twoStepEnrolled",
    "twostepenrolled": "twoStepEnrolled",
    "isenrolledin2sv": "twoStepEnrolled",
    "mfa": "twoStepEnrolled",
    "mfaenrolled": "twoStepEnrolled",
    "license": "license",
    "licenses": "license",
    "sku": "license",
    "lastlogin": "lastLogin",
    "lastsignin": "lastLogin",
    "timezone": "timeZone",
    "tz": "timeZone",
}


def _attr_norm_key(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _parse_attr_pairs(raw: str | None) -> list[tuple[str, str]]:
    if not raw:
        return []
    try:
        pairs = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(pairs, list):
        return []
    out: list[tuple[str, str]] = []
    for pair in pairs:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        k = str(pair[0]).strip()
        v = str(pair[1]).strip()
        if k and v:
            out.append((k, v))
    return out


def _parse_group_count(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        groups = json.loads(raw)
    except ValueError:
        return None
    return len(groups) if isinstance(groups, list) else None


def person_summary_fields(rows: list[DirectoryAccount]) -> dict[str, Any]:
    """Lightweight cross-tool summary fields for /api/v1/people rows."""
    ordered = sorted(rows, key=lambda r: (r.app != _IDP, r.app, r.external_id))
    department = ""
    title = ""
    privileges: list[str] = []
    seen_privs: set[str] = set()
    search_tokens: list[str] = []
    seen_tokens: set[str] = set()

    def _add_token(text: str | None) -> None:
        if not text:
            return
        tok = text.strip().lower()
        if tok and tok not in seen_tokens:
            seen_tokens.add(tok)
            search_tokens.append(tok)

    for row in ordered:
        _add_token(row.app)
        _add_token(tool_name(row.app))
        if row.privilege:
            priv = row.privilege.strip()
            if priv:
                if priv not in seen_privs:
                    seen_privs.add(priv)
                    privileges.append(priv)
                _add_token(priv)
        for key, value in _parse_attr_pairs(row.attributes):
            norm = _attr_norm_key(key)
            canonical = _CANONICAL_ATTRS.get(norm)
            if row.app == _IDP:
                if canonical == "department" and not department:
                    department = value
                elif canonical == "title" and not title:
                    title = value
            if norm != "status":
                _add_token(value)

    return {
        "department": department,
        "title": title,
        "standing_privileges": privileges,
        "search_attributes": " ".join(search_tokens),
    }


def build_person_profile(rows: list[DirectoryAccount], open_risks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Structured cross-tool directory profile for /api/v1/people/detail."""
    del open_risks  # Reserved for future risk-enriched profile signals.
    ordered = sorted(rows, key=lambda r: (r.app != _IDP, r.app, r.external_id))
    attributes: dict[str, str] = {}
    standing_privileges: list[dict[str, str]] = []
    seen_privs: set[tuple[str, str]] = set()
    linked_apps: list[dict[str, Any]] = []
    latest_seen: datetime | None = None

    for row in ordered:
        app_lbl = tool_name(row.app)
        if row.last_seen is not None and (latest_seen is None or row.last_seen > latest_seen):
            latest_seen = row.last_seen
        priv = row.privilege.strip() if row.privilege else None
        if priv:
            key_pair = (row.app, priv)
            if key_pair not in seen_privs:
                seen_privs.add(key_pair)
                standing_privileges.append({
                    "app": row.app,
                    "app_label": app_lbl,
                    "privilege": priv,
                })
        linked_apps.append({
            "app": row.app,
            "app_label": app_lbl,
            "external_id": row.external_id,
            "email": row.email,
            "status": row.status,
            "privilege": priv,
            "group_count": _parse_group_count(row.groups),
            "observed_at": _iso(row.last_seen),
        })
        for raw_key, value in _parse_attr_pairs(row.attributes):
            norm = _attr_norm_key(raw_key)
            if norm == "status":
                continue
            canonical = _CANONICAL_ATTRS.get(norm)
            if row.app == _IDP:
                target_key = canonical or raw_key
                attributes.setdefault(target_key, value)
            elif canonical:
                attributes.setdefault(canonical, value)
            else:
                attributes.setdefault(f"{row.app}:{raw_key}", value)

    return {
        "attributes": attributes,
        "standing_privileges": standing_privileges,
        "linked_apps": linked_apps,
        "last_observed_at": _iso(latest_seen),
    }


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




def _norm_group_key(name: str) -> str:
    cleaned = name.strip().lower().lstrip("@")
    if "@" in cleaned:
        cleaned = cleaned.split("@", 1)[0]
    return cleaned


def person_story(db: Session, person_id: str | None) -> dict[str, Any]:
    spec = get_spec(db)
    baseline_groups: dict[str, str] = {}
    for b in spec.baselines:
        for t in b.grants:
            norm = _norm_group_key(t.group)
            if not norm:
                continue
            baseline_groups.setdefault(f"{t.app}:{norm}", b.id)
            baseline_groups.setdefault(f"{_IDP}:{norm}", b.id)

    if not person_id:
        return {"lifecycle_since": None, "access": [], "risks": [], "baseline_groups": baseline_groups}

    from .groups.grouping import resource_link_for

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
            sla = sla_minutes_for(g.lifecycle, spec, app=g.app)
            overdue_minutes = max(0, finding.age_minutes - sla) if sla is not None else finding.age_minutes
        res_label, _res_url, res_type = resource_link_for(
            spec,
            app=g.app,
            baseline_id="" if g.baseline_id == NO_BASELINE else (g.baseline_id or ""),
            group_name=g.group_name or "",
            hop_kind=(finding.root_kind or finding.hop_kind) if finding else "",
            type_id=(finding.type_id or "") if finding else "",
            kind=finding.kind if finding else "",
            fallback_resource=g.group_name or "",
            person_email=g.person_email or "",
        )
        issue_id = (finding.group_id or f"f-{finding.id}") if finding else None
        test_id = issue_id or (f"access:leaver:{g.app}" if g.lifecycle == "leaver" else f"access:active:{g.app}")
        access.append({
            "grant_id": g.id, "app": g.app, "group": g.group_name,
            "baseline_id": "" if g.baseline_id == NO_BASELINE else (g.baseline_id or ""),
            "resource": res_label or g.group_name,
            "resource_type": res_type,
            "lifecycle": g.lifecycle,
            "result": g.result, "phase": g.phase,
            "overdue_minutes": overdue_minutes,
            "arrived_at": _iso(arrived_at),
            "minutes": minutes, "took": human_age(minutes) if minutes is not None else None,
            "arrived_before_history": before_history or at_first_check,
            "issue_id": issue_id,
            "test_id": test_id,
        })

    risks = []
    rows = db.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id).where(
        Risk.tenant == settings.tenant, Risk.person_id == person_id, Finding.status.in_(OPEN))).all()
    for f, r in sorted(rows, key=lambda fr: fr[0].first_seen):
        raw_group = r.group_name or ""
        res_label, _res_url, res_type = resource_link_for(
            spec,
            app=r.app,
            baseline_id="" if r.baseline_id == NO_BASELINE else (r.baseline_id or ""),
            group_name=raw_group,
            hop_kind=f.root_kind or f.hop_kind,
            type_id=f.type_id or "",
            kind=f.kind,
            fallback_resource=raw_group or r.label,
            person_email=r.person_email or "",
        )
        if f.type_id == "ungoverned_group_membership" and " · " in raw_group:
            clean_resource = raw_group.split(" · ", 1)[1].strip()
        else:
            clean_resource = res_label or raw_group or r.label
        issue_id = f.group_id or f"f-{f.id}"
        risks.append({
            "finding_id": f.id, "issue_id": issue_id, "test_id": issue_id,
            "type_id": f.type_id,
            "app": r.app, "label": r.label,
            "group": raw_group,
            "resource": clean_resource,
            "resource_type": res_type,
            "step": f.hop_name, "first_seen": _iso(f.first_seen),
        })
    since = max((g.lifecycle_since for g in grants
                 if g.lifecycle in ("mover", "leaver") and g.lifecycle_since), default=None)
    return {
        "lifecycle_since": _iso(since),
        "access": access,
        "risks": risks,
        "baseline_groups": baseline_groups,
    }
