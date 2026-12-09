"""Synthetic administrative changes for the development tenant.

Shaped like Okta System Log events and Google Workspace Admin Reports
activities, and anchored on the database so they line up with what the UI
shows: each open finding gets the change that plausibly caused it, a few
minutes before the finding was first seen, and each scripted past episode gets
the change that broke it and the one that fixed it. GCP and Slack have no
change feed in this product yet, so their problems have no recorded change,
which is also what a live tenant would show. Every row is marked synthetic.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ChangeEventRow, Finding, Grant
from ..spec import Spec
from .base import raw_json
from .demo_data_history import EPISODES, _key
from .plugin import ChangeEvent

DOMAIN = "acme.test"
OKTA_ADMIN = "okta-admin@acme.test"
GW_ADMIN = "admin@acme.test"


from .okta import push_signal  # noqa: E402


def _uid(*parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"


def _stamp(when: datetime) -> str:
    return when.isoformat(timespec="milliseconds") + "Z"


def okta_event(when: datetime, event_type: str, message: str, *, actor: str = OKTA_ADMIN,
               groups: tuple[str, ...] = (), people: tuple[str, ...] = (),
               result: str = "SUCCESS", reason: str | None = None) -> ChangeEvent:
    uid = _uid("okta", event_type, _stamp(when), *groups, *people)
    targets = [
        {"id": "00g" + uid[:17].replace("-", ""), "type": "UserGroup", "alternateId": "unknown", "displayName": g}
        for g in groups
    ] + [
        {"id": "00u" + uid[-17:].replace("-", ""), "type": "User", "alternateId": p, "displayName": p.split("@")[0]}
        for p in people
    ]
    system = actor == "system@okta.com"
    raw = {
        "uuid": uid,
        "published": _stamp(when),
        "eventType": event_type,
        "version": "0",
        "severity": "WARN" if result == "FAILURE" else "INFO",
        "displayMessage": message,
        "actor": {
            "id": "0oa" + uid[:14].replace("-", "") if system else "00u" + uid[:14].replace("-", ""),
            "type": "PublicClientApp" if system else "User",
            "alternateId": actor,
            "displayName": "Okta System" if system else actor.split("@")[0],
        },
        "outcome": {"result": result, "reason": reason},
        "target": targets,
        "transaction": {"type": "JOB" if system else "WEB", "id": uid[:20]},
    }
    return ChangeEvent(
        external_id=uid, occurred_at=when, actor=actor, action=event_type, summary=message,
        groups=groups, people=people, outcome=result, raw=raw_json(raw),
        signal=push_signal(event_type, result),
    )


def workspace_event(when: datetime, name: str, *, group: str | None = None, person: str | None = None,
                    actor: str = GW_ADMIN, extra: dict[str, Any] | None = None) -> ChangeEvent:
    params = []
    if person:
        params.append({"name": "USER_EMAIL", "value": person})
    if group:
        params.append({"name": "GROUP_EMAIL", "value": group})
    for key, value in (extra or {}).items():
        params.append({"name": key, "value": value})
    unique = str(int(hashlib.sha256(f"{name}{_stamp(when)}{group}{person}".encode()).hexdigest()[:15], 16))
    raw = {
        "kind": "admin#reports#activity",
        "id": {"time": _stamp(when), "uniqueQualifier": unique, "applicationName": "admin",
               "customerId": "C03az79cb"},
        "actor": {"email": actor, "profileId": "1146" + unique[:14]},
        "ipAddress": "203.0.113.24",
        "events": [{"type": "GROUP_SETTINGS" if group else "USER_SETTINGS", "name": name, "parameters": params}],
    }
    summary = name.replace("_", " ").lower()
    if person and group:
        summary += f": {person} in {group}"
    elif group:
        summary += f": {group}"
    elif person:
        summary += f": {person}"
    return ChangeEvent(
        external_id=f"{unique}:0", occurred_at=when, actor=actor, action=name, summary=summary,
        groups=tuple(g for g in (group,) if g), people=tuple(p for p in (person,) if p),
        raw=raw_json(raw),
    )


def _finding_events(grant: Grant, finding: Finding, sla: timedelta) -> list[tuple[str, ChangeEvent]]:
    start = finding.first_seen
    email = grant.person_email or ""
    group = grant.group_name
    key = (grant.app, grant.group_name, grant.person_id)
    if grant.app == "workspace" and group == "app-support-l1":
        events = [("okta", okta_event(
            start - timedelta(minutes=6), "group.user_membership.add",
            f"Add user to group membership: {group}", actor="okta-rules@acme.test",
            groups=(group,), people=(email,),
        ))]
        if key[2] == "u-sulu":
            return events  # still in flight: nothing failed
        events.append(("okta", okta_event(
            start - timedelta(minutes=1), "application.provision.group_push.push_memberships",
            f"Push group memberships to Google Workspace: mapping in ERROR, {email} not pushed",
            actor="system@okta.com", groups=(group,), people=(email,), result="FAILURE",
            reason="Google API error: 409 Member already exists in another push; mapping set to ERROR",
        )))
        return events
    if grant.app == "workspace" and group == "emea-oncall":
        return [("workspace", workspace_event(
            start - timedelta(minutes=35), "CREATE_GROUP", group=f"{group}@{DOMAIN}", actor=GW_ADMIN,
        ))]
    if grant.app == "workspace" and group == "eng-platform":
        return [("workspace", workspace_event(
            start, "REMOVE_GROUP_MEMBER", group=f"{group}@{DOMAIN}", person=email, actor=GW_ADMIN,
        ))]
    if grant.app == "gcp" and group == "eng-platform" and finding.hop_kind == "group_expansion":
        return [("okta", okta_event(
            start - timedelta(minutes=2), "application.provision.group_push.push_memberships",
            "Push group memberships to Google Workspace: 3 of 4 members pushed",
            actor="system@okta.com", groups=(group,), people=(email,), result="FAILURE",
            reason="Partial push: 1 member skipped after a transient 503 from Google",
        ))]
    if grant.app == "gcp" and group == "fin-analysts":
        return [("okta", okta_event(
            start - timedelta(minutes=3), "group.profile.update",
            "Update group profile: name fin-analysts-prod changed to fin-analysts",
            groups=("fin-analysts", "fin-analysts-prod"),
        ))]
    if grant.app == "slack" and group == "sales-emea":
        return [("okta", okta_event(
            start - timedelta(minutes=1), "application.provision.user.push",
            f"Push user to Slack failed: {email}", actor="system@okta.com",
            groups=(group,), people=(email,), result="FAILURE",
            reason="SCIM 400 User not found: U07QX2B9K1M (deleted downstream)",
        ))]
    return []


def _episode_events(grant: Grant, now: datetime) -> list[tuple[str, ChangeEvent]]:
    email = grant.person_email or ""
    out = []
    for episode in EPISODES.get(_key(grant), []):
        began = now - timedelta(days=episode.days_ago)
        ended = began + timedelta(minutes=episode.minutes)
        group_email = f"{grant.group_name}@{DOMAIN}"
        if episode.hop_kind == "push":
            out.append(("okta", okta_event(
                began - timedelta(minutes=2), "application.provision.group_push.push_memberships",
                "Push group memberships to Google Workspace: mapping in ERROR", actor="system@okta.com",
                groups=(grant.group_name,), result="FAILURE", reason="Google API error: 503 backend unavailable",
            )))
            out.append(("okta", okta_event(
                ended, "application.provision.group_push.push_memberships",
                "Push Now: group memberships pushed to Google Workspace", actor="it-admin@acme.test",
                groups=(grant.group_name,),
            )))
        elif episode.hop_kind == "app_state" and episode.actual == "suspended":
            out.append(("workspace", workspace_event(began, "SUSPEND_USER", person=email)))
            out.append(("workspace", workspace_event(ended, "UNSUSPEND_USER", person=email)))
        elif episode.hop_kind == "app_state":
            out.append(("workspace", workspace_event(began, "REMOVE_GROUP_MEMBER", group=group_email, person=email)))
            out.append(("workspace", workspace_event(ended, "ADD_GROUP_MEMBER", group=group_email, person=email,
                                                     actor="okta-provisioning@acme.test")))
        elif episode.hop_kind == "scim":
            out.append(("okta", okta_event(
                began, "application.provision.user.push", f"Push user to Slack failed: {email}",
                actor="system@okta.com", groups=(grant.group_name,), people=(email,), result="FAILURE",
                reason="SCIM 429 Too Many Requests",
            )))
    return out


def seed_changes(session: Session, spec: Spec, now: datetime) -> int:
    """Store synthetic change events once per database."""
    from ..changes import store_events

    tenant = spec.tenant
    exists = session.scalar(
        select(ChangeEventRow.id).where(ChangeEventRow.tenant == tenant, ChangeEventRow.synthetic.is_(True)).limit(1)
    )
    if exists is not None:
        return 0
    sla = timedelta(minutes=spec.sla_minutes)
    grants = {g.id: g for g in session.scalars(select(Grant).where(Grant.tenant == tenant))}
    by_source: dict[str, dict[str, ChangeEvent]] = {}
    for finding in session.scalars(select(Finding).where(Finding.status != "closed")):
        grant = grants.get(finding.grant_id) if finding.grant_id is not None else None
        if grant is None:
            continue
        for source, event in _finding_events(grant, finding, sla):
            by_source.setdefault(source, {})[event.external_id] = event
    for grant in grants.values():
        for source, event in _episode_events(grant, now):
            by_source.setdefault(source, {})[event.external_id] = event
    added = 0
    for source, events in by_source.items():
        added += store_events(session, tenant, source, list(events.values()), synthetic=True)
    session.commit()
    return added
