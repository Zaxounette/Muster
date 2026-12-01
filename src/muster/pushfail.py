"""Push failures reported by the IdP's own log, as proof of a push root cause.

The IdP plugin classifies its log events into a vendor-neutral ``signal``
(``push_failed`` or ``push_succeeded``). Per group, the latest push signal in
the lookback window wins. A group whose latest signal is a failure has a broken
push. Grants of that group that already fail at the app get the push step
marked as failed, with the IdP's own message and reason, so the push becomes
the root cause. Grants that look fine are not flagged: one failed member must
not make the whole group drift.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .connectors.base import NON_VERDICT_KINDS
from .connectors.plugin import idp_label
from .evaluate import GrantResult
from .models import ChangeEventRow
from .textkeys import email_key

LOOKBACK = timedelta(hours=24)
PUSH_FAILED = "push_failed"
PUSH_SUCCEEDED = "push_succeeded"
SIGNALS = (PUSH_FAILED, PUSH_SUCCEEDED)
# A1: one person's push or provisioning (a skipped member, a failed create).
PERSON_FAILED = "push_failed_person"
PERSON_SUCCEEDED = "push_succeeded_person"
PERSON_SIGNALS = (PERSON_FAILED, PERSON_SUCCEEDED)
ANY_GROUP = "*"


def _keys(group: str) -> set[str]:
    group = group.lower()
    return {group, group.split("@", 1)[0]}


def _normalize_app(name: str) -> str | None:
    text = (name or "").strip().lower()
    if not text:
        return None
    if "slack" in text:
        return "slack"
    if "google cloud" in text or text == "gcp":
        return "gcp"
    if "google" in text or "gsuite" in text or "workspace" in text:
        return "workspace"
    return text


def _event_app(row: ChangeEventRow) -> str | None:
    """Extract the target app name from an event's structured raw payload, if present."""
    try:
        raw = json.loads(row.raw or "{}")
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("app"), str) and raw["app"].strip():
        return _normalize_app(raw["app"])
    for target in raw.get("target") or []:
        if not isinstance(target, dict):
            continue
        if target.get("type") == "AppInstance":
            candidate = str(target.get("alternateId") or target.get("displayName") or "")
            app = _normalize_app(candidate)
            if app:
                return app
    return None


def _scoped_key(app: str | None, key: str) -> str:
    return f"{app}:{key}" if app else key


def active_push_failures(session: Session, tenant: str, now: datetime) -> dict[str, ChangeEventRow]:
    """Group key (scoped by app when known) -> failure event, where latest push signal failed."""
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == tenant, ChangeEventRow.signal.in_(SIGNALS),
               ChangeEventRow.occurred_at >= now - LOOKBACK)
        .order_by(ChangeEventRow.occurred_at)
    ).all()
    latest: dict[str, ChangeEventRow] = {}
    for row in rows:
        app = _event_app(row)
        for group in json.loads(row.groups or "[]"):
            for key in _keys(group):
                latest[_scoped_key(app, key)] = row
    return {key: row for key, row in latest.items() if row.signal == PUSH_FAILED}


def active_person_push_failures(session: Session, tenant: str,
                                now: datetime) -> dict[tuple[str, str], ChangeEventRow]:
    """(person email, [app:]group key or [app:]"*") -> failure event, where latest signal failed."""
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == tenant, ChangeEventRow.signal.in_(PERSON_SIGNALS),
               ChangeEventRow.occurred_at >= now - LOOKBACK)
        .order_by(ChangeEventRow.occurred_at)
    ).all()
    latest: dict[tuple[str, str], ChangeEventRow] = {}
    for row in rows:
        app = _event_app(row)
        groups = json.loads(row.groups or "[]")
        for person in json.loads(row.people or "[]"):
            person = email_key(person)
            if row.signal == PERSON_SUCCEEDED:
                # A success for the person only clears failures for the same app (or unscoped when app is unknown).
                if app:
                    prefix = f"{app}:"
                    for earlier in [k for k in latest if k[0] == person and k[1].startswith(prefix)]:
                        latest[earlier] = row
                    latest[(person, _scoped_key(app, ANY_GROUP))] = row
                else:
                    for earlier in [k for k in latest if k[0] == person and ":" not in k[1]]:
                        latest[earlier] = row
                    latest[(person, ANY_GROUP)] = row
                continue
            for group_key in ({k for g in groups for k in _keys(g)} or {ANY_GROUP}):
                latest[(person, _scoped_key(app, group_key))] = row
    return {key: row for key, row in latest.items() if row.signal == PERSON_FAILED}


def _reason(row: ChangeEventRow) -> str | None:
    try:
        return ((json.loads(row.raw or "{}").get("outcome") or {}).get("reason")) or None
    except (ValueError, AttributeError):
        return None


def _app_matches(event: ChangeEventRow, grant_app: str) -> bool:
    ev_app = _event_app(event)
    return ev_app is None or ev_app == grant_app.lower()


def _group_event(result: GrantResult, failures: dict[str, ChangeEventRow]) -> ChangeEventRow | None:
    app = result.app.lower()
    for k in _keys(result.group):
        scoped = f"{app}:{k}"
        if scoped in failures:
            return failures[scoped]
    for k in _keys(result.group):
        if k in failures and _app_matches(failures[k], app):
            return failures[k]
    return None


def _person_event(result: GrantResult, people: dict[tuple[str, str], ChangeEventRow]) -> ChangeEventRow | None:
    email = email_key(result.person_email)
    if not email:
        return None
    app = result.app.lower()
    for k in _keys(result.group):
        scoped = (email, f"{app}:{k}")
        if scoped in people:
            return people[scoped]
    if (email, f"{app}:{ANY_GROUP}") in people:
        return people[(email, f"{app}:{ANY_GROUP}")]
    for k in _keys(result.group):
        ev = people.get((email, k))
        if ev is not None and _app_matches(ev, app):
            return ev
    ev = people.get((email, ANY_GROUP))
    if ev is not None and _app_matches(ev, app):
        return ev
    return None


def apply_push_failures(results: list[GrantResult], failures: dict[str, ChangeEventRow],
                        people: dict[tuple[str, str], ChangeEventRow] | None = None) -> list[GrantResult]:
    people = people or {}
    if not failures and not people:
        return results
    out = []
    for result in results:
        # A group failure wins over a person failure for the same grant (A1).
        event = _group_event(result, failures) or _person_event(result, people)
        push_index = next((i for i, h in enumerate(result.hops) if h.kind == "push"), None)
        failing_after = push_index is not None and any(
            h.status == "drift" for h in result.hops[push_index + 1:] if h.kind not in NON_VERDICT_KINDS)
        if event is None or push_index is None or result.lifecycle != "active" or not failing_after:
            out.append(result)
            continue
        reason = _reason(event) or ("not assigned to the app, or not provisioned there yet"
                                    if "users.ignored" in (event.action or "") else None)
        push = result.hops[push_index]
        hops = list(result.hops)
        what = (f"{idp_label()} skipped or failed this person in the push" if event.signal == PERSON_FAILED
                else f"{idp_label()} reported a push failure")
        hops[push_index] = replace(
            push, status="drift",
            # The time is in the raw event, not in a sentence (M5: no "Z" times).
            detail=f"{what}: {event.summary}"[:400],
            evidence=f"change log · {event.action}",
            note=(f"Reason from {idp_label()}: {reason}. " if reason else "")
            + "Fix the cause, then push the group again. A push that failed does not replay by itself.",
            raw=event.raw or push.raw,
        )
        # The app-side failure stems from the push.
        for i in range(push_index + 1, len(hops)):
            if hops[i].status == "drift" and hops[i].kind not in NON_VERDICT_KINDS and not hops[i].caused_by:
                hops[i] = replace(hops[i], caused_by="push")
        out.append(replace(result, hops=tuple(hops)))
    return out
