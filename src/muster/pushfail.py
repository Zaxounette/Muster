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


def active_push_failures(session: Session, tenant: str, now: datetime) -> dict[str, ChangeEventRow]:
    """Group key -> the failure event, for groups whose latest push signal failed."""
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == tenant, ChangeEventRow.signal.in_(SIGNALS),
               ChangeEventRow.occurred_at >= now - LOOKBACK)
        .order_by(ChangeEventRow.occurred_at)
    ).all()
    latest: dict[str, ChangeEventRow] = {}
    for row in rows:
        for group in json.loads(row.groups or "[]"):
            for key in _keys(group):
                latest[key] = row
    return {key: row for key, row in latest.items() if row.signal == PUSH_FAILED}


def active_person_push_failures(session: Session, tenant: str,
                                now: datetime) -> dict[tuple[str, str], ChangeEventRow]:
    """(person email, group key or "*") -> the failure event, where that person's latest signal failed."""
    rows = session.scalars(
        select(ChangeEventRow)
        .where(ChangeEventRow.tenant == tenant, ChangeEventRow.signal.in_(PERSON_SIGNALS),
               ChangeEventRow.occurred_at >= now - LOOKBACK)
        .order_by(ChangeEventRow.occurred_at)
    ).all()
    latest: dict[tuple[str, str], ChangeEventRow] = {}
    for row in rows:
        groups = json.loads(row.groups or "[]")
        for person in json.loads(row.people or "[]"):
            person = email_key(person)
            if row.signal == PERSON_SUCCEEDED:
                # A success for the person clears every failure of theirs before it.
                for earlier in [k for k in latest if k[0] == person]:
                    latest[earlier] = row
                latest[(person, ANY_GROUP)] = row
                continue
            for group_key in ({k for g in groups for k in _keys(g)} or {ANY_GROUP}):
                latest[(person, group_key)] = row
    return {key: row for key, row in latest.items() if row.signal == PERSON_FAILED}


def _reason(row: ChangeEventRow) -> str | None:
    try:
        return ((json.loads(row.raw or "{}").get("outcome") or {}).get("reason")) or None
    except (ValueError, AttributeError):
        return None


def _person_event(result: GrantResult, people: dict[tuple[str, str], ChangeEventRow]) -> ChangeEventRow | None:
    email = email_key(result.person_email)
    if not email:
        return None
    return next((people[(email, k)] for k in _keys(result.group) if (email, k) in people),
                people.get((email, ANY_GROUP)))


def apply_push_failures(results: list[GrantResult], failures: dict[str, ChangeEventRow],
                        people: dict[tuple[str, str], ChangeEventRow] | None = None) -> list[GrantResult]:
    people = people or {}
    if not failures and not people:
        return results
    out = []
    for result in results:
        # A group failure wins over a person failure for the same grant (A1).
        event = next((failures[k] for k in _keys(result.group) if k in failures), None) or _person_event(
            result, people)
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
