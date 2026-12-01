"""HR import health for Okta (S4, v0.62.0). Read-only, pure functions.

Two checks that protect every other check: a stopped HR import freezes old
state in every downstream grant.

- Import health, from System Log events: ``system.import.start``,
  ``system.import.complete`` (outcome SUCCESS or FAILURE) and
  ``system.import.roadblock`` (an import safeguard stopped the import).
  Every app that imports is an HR source here; no HR vendor is named.
- Termination timing, from profile attributes: the HR end date (attribute
  ``terminationDate`` by default) and Okta's standard ``timezone``.

The Okta connector feeds real reads; the synthetic tenant feeds Okta-shaped
data, so both run the same logic.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..textkeys import email_key
from ..timeutil import iso_z, parse_instant
from .base import Person, raw_json
from .plugin import ConfigIssue

IMPORT_TYPES = ("import_safeguard_stop", "import_failed", "import_stale")
TERMINATION_TYPES = ("active_after_termination", "termination_lag")
JML_TIMING_TYPES = (
    "joiner_stuck_staged",
    "premature_access",
    "suspended_split_brain",
    "active_after_contract_end",
)
HR_FINDING_TYPES = IMPORT_TYPES + TERMINATION_TYPES + JML_TIMING_TYPES

IMPORT_WINDOW = timedelta(days=7)
IMPORT_MAX_AGE = timedelta(hours=48)
IMPORT_MAX_RUN = timedelta(hours=6)
TERMINATION_GRACE = timedelta(hours=4)
DEFAULT_TERMINATION_ATTRIBUTE = "terminationDate"
HIRE_DATE_ATTRIBUTES = ("hireDate", "startDate")
CONTRACT_END_ATTRIBUTES = ("contractEndDate", "endDate")
IMPORT_LOG_FILTER = 'eventType sw "system.import"'


def _issue(code: str, subject: str, item: str, *, people: tuple[str, ...] = (), raw: str | None = None) -> ConfigIssue:
    return ConfigIssue(code=code, subject=subject, step_kind=None, people=people, raw=raw, item=item)


def duration(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    if hours < 1:
        return f"{max(1, int(delta.total_seconds() // 60))} minutes"
    if hours < 48:
        return f"{hours} hour" + ("" if hours == 1 else "s")
    return f"{hours // 24} days"


# -- import health -------------------------------------------------------------

def _app(event: dict[str, Any]) -> tuple[str, str] | None:
    for target in event.get("target") or []:
        if str(target.get("type") or "").lower() in ("appinstance", "app"):
            return str(target.get("id") or target.get("displayName") or "?"), str(
                target.get("displayName") or target.get("alternateId") or target.get("id") or "?")
    return None


def import_issues(events: Iterable[dict[str, Any]], now: datetime) -> list[ConfigIssue]:
    """One row per importing app whose import stopped, failed or did not run."""
    by_app: dict[str, tuple[str, list[dict[str, Any]]]] = {}
    for event in events:
        app = _app(event)
        if app is None or not str(event.get("eventType") or "").startswith("system.import."):
            continue
        by_app.setdefault(app[0], (app[1], []))[1].append(event)

    issues: list[ConfigIssue] = []
    for app_id, (name, items) in sorted(by_app.items(), key=lambda kv: kv[1][0].lower()):
        def last(kind: str, result: str | None = None, items: list[dict[str, Any]] = items) -> datetime | None:
            times = [parse_instant(e.get("published")) for e in items
                     if e.get("eventType") == f"system.import.{kind}"
                     and (result is None or str((e.get("outcome") or {}).get("result") or "").upper() == result)]
            found = [t for t in times if t is not None]
            return max(found) if found else None

        success = last("complete", "SUCCESS")
        failure = last("complete", "FAILURE")
        roadblock = last("roadblock")
        start = last("start")
        ended = max((t for t in (success, failure, roadblock) if t is not None), default=None)
        since_success = f"last successful import {duration(now - success)} ago" if success else \
            f"no successful import in {IMPORT_WINDOW.days} days"
        raw = raw_json({"app": {"id": app_id, "name": name},
                        "events": sorted(items, key=lambda e: str(e.get("published") or ""))[-5:]})
        subject = f"app {name}"
        if roadblock and (success is None or roadblock > success):
            issues.append(_issue("import_safeguard_stop", subject,
                                 f"stopped {duration(now - roadblock)} ago by an import safeguard; {since_success}",
                                 raw=raw))
        elif failure and (success is None or failure > success):
            issues.append(_issue("import_failed", subject,
                                 f"failed {duration(now - failure)} ago; {since_success}", raw=raw))
        elif start and (ended is None or start > ended) and now - start > IMPORT_MAX_RUN:
            issues.append(_issue("import_stale", subject,
                                 f"started {duration(now - start)} ago and did not end; {since_success}", raw=raw))
        elif success is None or now - success > IMPORT_MAX_AGE:
            issues.append(_issue("import_stale", subject, since_success, raw=raw))
    return issues


# -- termination timing ----------------------------------------------------------

def _zone(name: object) -> tuple[timezone | ZoneInfo, str]:
    if isinstance(name, str) and name.strip():
        try:
            return ZoneInfo(name.strip()), name.strip()
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return UTC, "UTC"


def end_of_access(value: object, zone_name: object) -> tuple[datetime, str] | None:
    """When access must end, as naive UTC, and the time zone used.

    A date means the end of that day in the person's time zone (UTC when the
    profile has none). A date and time is exact; without an offset, it is in
    the person's time zone.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()  # #40: fromisoformat reads "Z" (Python 3.11+)
    zone, label = _zone(zone_name)
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
        else:
            local = datetime.fromisoformat(text)
            if local.tzinfo is None:
                local = local.replace(tzinfo=zone)
    except ValueError:
        return None
    return local.astimezone(UTC).replace(tzinfo=None), label


STILL_ACTIVE = {"active", "locked_out", "recovery", "password_expired"}
INACTIVE = {"deprovisioned", "suspended"}


def termination_issues(people: Iterable[Person], attribute: str, now: datetime) -> list[ConfigIssue]:
    """One row per person: still active after the end date, or deactivated late."""
    issues: list[ConfigIssue] = []
    attribute = attribute or DEFAULT_TERMINATION_ATTRIBUTE
    for person in people:
        value = person.attributes.get(attribute)
        end = end_of_access(value, person.attributes.get("timezone"))
        if end is None:
            continue
        ends_at, zone = end
        subject = person.email or person.name or person.id
        raw = raw_json({attribute: value, "timezone": person.attributes.get("timezone"), "status": person.status,
                        "statusChanged": iso_z(person.status_changed) if person.status_changed else None,
                        "end_of_access_utc": iso_z(ends_at)})
        if person.status in STILL_ACTIVE and now - ends_at > TERMINATION_GRACE:
            issues.append(_issue("active_after_termination", subject,
                                 f"end date {value} ({zone}); still active {duration(now - ends_at)} after it",
                                 people=(person.id,), raw=raw))
        elif person.status in INACTIVE and person.status_changed is not None \
                and person.status_changed - ends_at > TERMINATION_GRACE:
            issues.append(_issue("termination_lag", subject,
                                 f"end date {value} ({zone}); deactivated {duration(person.status_changed - ends_at)} "
                                 "after it", people=(person.id,), raw=raw))
    return issues


def start_of_access(value: object, zone_name: object) -> tuple[datetime, str] | None:
    """When access may start, as naive UTC, and the time zone used."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    zone, label = _zone(zone_name)
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            local = datetime.combine(day, time.min, tzinfo=zone)
        else:
            local = datetime.fromisoformat(text)
            if local.tzinfo is None:
                local = local.replace(tzinfo=zone)
    except ValueError:
        return None
    return local.astimezone(UTC).replace(tzinfo=None), label


def _first_attr(attributes: Mapping[str, object], names: tuple[str, ...]) -> tuple[str, object] | None:
    for name in names:
        val = attributes.get(name)
        if isinstance(val, str) and val.strip():
            return name, val
    return None


def lifecycle_timing_issues(
    people: Iterable[Person],
    now: datetime,
    termination_attribute: str = DEFAULT_TERMINATION_ATTRIBUTE,
    app_active_emails: Mapping[str, frozenset[str]] | None = None,
) -> list[ConfigIssue]:
    """#214: joiner stuck staged, premature pre-hire access, suspended split-brain, contract end."""
    issues: list[ConfigIssue] = []
    term_attr = termination_attribute or DEFAULT_TERMINATION_ATTRIBUTE
    app_active = app_active_emails or {}
    for person in people:
        subject = person.email or person.name or person.id
        tz = person.attributes.get("timezone")

        # 1 & 2: Joiner stuck in staged/provisioned, or premature active access before hireDate/startDate.
        hire = _first_attr(person.attributes, HIRE_DATE_ATTRIBUTES)
        if hire is not None:
            hire_attr, hire_val = hire
            parsed = start_of_access(hire_val, tz)
            if parsed is not None:
                starts_at, zone = parsed
                raw = raw_json({
                    hire_attr: hire_val,
                    "timezone": tz,
                    "status": person.status,
                    "start_of_access_utc": iso_z(starts_at),
                })
                if person.status in ("staged", "provisioned") and now - starts_at > TERMINATION_GRACE:
                    issues.append(_issue(
                        "joiner_stuck_staged",
                        subject,
                        f"{hire_attr} {hire_val} ({zone}); still {person.status} {duration(now - starts_at)} after it",
                        people=(person.id,),
                        raw=raw,
                    ))
                elif person.status in STILL_ACTIVE and starts_at > now:
                    issues.append(_issue(
                        "premature_access",
                        subject,
                        f"{hire_attr} {hire_val} ({zone}); active {duration(starts_at - now)} before start date",
                        people=(person.id,),
                        raw=raw,
                    ))

        # 3: Suspended split-brain (active downstream account, or suspended past terminationDate).
        if person.status == "suspended":
            email = email_key(person.email)
            active_apps = sorted(app for app, emails in app_active.items() if email and email in emails)
            term_val = person.attributes.get(term_attr)
            term_end = end_of_access(term_val, tz)
            past_term = term_end is not None and now - term_end[0] > TERMINATION_GRACE
            if active_apps or past_term:
                parts = []
                if active_apps:
                    parts.append(f"active in {', '.join(active_apps)} while suspended in Okta")
                if past_term and term_end is not None:
                    parts.append(f"{term_attr} {term_val} ({term_end[1]}) passed {duration(now - term_end[0])} ago")
                raw = raw_json({
                    "status": person.status,
                    "active_apps": active_apps,
                    term_attr: term_val,
                    "timezone": tz,
                })
                issues.append(_issue(
                    "suspended_split_brain",
                    subject,
                    "; ".join(parts),
                    people=(person.id,),
                    raw=raw,
                ))

        # 4: Contractor still active past contractEndDate / endDate.
        if person.status in STILL_ACTIVE:
            contract = _first_attr(person.attributes, CONTRACT_END_ATTRIBUTES)
            if contract is not None and contract[0] != term_attr:
                c_attr, c_val = contract
                c_end = end_of_access(c_val, tz)
                if c_end is not None and now - c_end[0] > TERMINATION_GRACE:
                    ends_at, zone = c_end
                    raw = raw_json({
                        c_attr: c_val,
                        "timezone": tz,
                        "status": person.status,
                        "end_of_access_utc": iso_z(ends_at),
                    })
                    issues.append(_issue(
                        "active_after_contract_end",
                        subject,
                        f"{c_attr} {c_val} ({zone}); still active {duration(now - ends_at)} after it",
                        people=(person.id,),
                        raw=raw,
                    ))
    return issues
