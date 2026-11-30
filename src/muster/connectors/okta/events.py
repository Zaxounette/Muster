from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ...timeutil import parse_instant
from ..base import Person, PushMapping, raw_json
from ..plugin import (
    ChangeEvent,
)

if TYPE_CHECKING:
    from .client import OktaConnector

# System Log event types that report a failed group push (Okta event type
# catalog). Okta retries ".failed" itself; ".failed.with.error" needs an admin.
PUSH_FAILED_TYPES = frozenset({
    "application.provision.group_push.mapping.update.or.delete.failed",
    "application.provision.group_push.mapping.update.or.delete.failed.with.error",
    "application.provision.group_membership.update",
    "application.provision.group.verify_exists",
    "application.provision.group_push.mapping.app.group.renamed.failed",
    "application.provision.group_push.mapping.deactivated.source.group.renamed.failed",
})
PUSH_SUCCESS_TYPES = frozenset({
    "application.provision.group_push.push_memberships",
    "application.provision.group_push.pushed",
})


# A1: events about single people (Okta event type catalog and support docs).
PERSON_SKIPPED_TYPES = frozenset({"app.user_management.grouppush.mapping.okta.users.ignored"})
PERSON_PROVISION_TYPES = frozenset({
    "application.provision.user.push",
    "application.provision.user.sync",
    "application.provision.user.push_profile",
})


def push_signal(event_type: str, outcome: str | None) -> str | None:
    """push_failed / push_succeeded for group push events; the _person forms for one person (A1)."""
    failed = (outcome or "").upper() == "FAILURE"
    if event_type in PERSON_SKIPPED_TYPES:
        return "push_failed_person"
    if event_type in PERSON_PROVISION_TYPES:
        if failed:
            return "push_failed_person"
        if (outcome or "").upper() == "SUCCESS":
            return "push_succeeded_person"
        return None
    if event_type in PUSH_FAILED_TYPES or (
        event_type.startswith("app.user_management.grouppush") and "error" in event_type
    ):
        return "push_failed"
    if event_type.startswith("application.provision.group_push") and failed:
        return "push_failed"
    if event_type in PUSH_SUCCESS_TYPES:
        return "push_succeeded"
    return None


def _push_state(mapping: dict[str, Any], app_id: str) -> PushMapping:
    """A Group Push mapping's state: ACTIVE, INACTIVE or ERROR (Okta's statuses)."""
    raw = raw_json({**mapping, "appId": app_id})
    status = str(mapping.get("status", "")).upper()
    last = mapping.get("lastPush") or mapping.get("lastUpdated") or "unknown"
    if status == "ERROR":
        summary = str(mapping.get("errorSummary") or "").strip()
        return PushMapping(
            "drift", "Group Push mapping in ERROR" + (f": {summary[:120]}" if summary else ""),
            f"last push {last}", "Reactivating a mapping does not replay missed changes.", raw=raw)
    if status == "INACTIVE":
        return PushMapping("drift", "Group Push mapping INACTIVE: Okta does not push this group",
                           f"last push {last}", "Activate the mapping, then push the group again.", raw=raw)
    return PushMapping("ok", f"Group Push mapping {status or 'ACTIVE'}", f"last push {last}", raw=raw)


def _okta_event(item: dict[str, Any]) -> ChangeEvent:
    groups, people = [], []
    for target in item.get("target") or []:
        kind = target.get("type")
        if kind == "UserGroup":
            groups.append(target.get("displayName") or target.get("alternateId") or "")
        elif kind == "User":
            people.append(target.get("alternateId") or "")
    published = item.get("published") or ""
    occurred = parse_instant(published) or datetime.now(UTC).replace(tzinfo=None)
    actor = item.get("actor") or {}
    return ChangeEvent(
        external_id=item.get("uuid") or published,
        occurred_at=occurred,
        actor=actor.get("alternateId") or actor.get("displayName") or "",
        action=item.get("eventType") or "unknown",
        summary=item.get("displayMessage") or "",
        groups=tuple(g for g in groups if g),
        people=tuple(p for p in people if p),
        outcome=(item.get("outcome") or {}).get("result"),
        raw=raw_json(item),
        signal=push_signal(item.get("eventType") or "", (item.get("outcome") or {}).get("result")),
    )


def _person(user: dict[str, Any]) -> Person:
    profile = user.get("profile", {})
    status = str(user.get("status", "ACTIVE")).lower()
    changed = parse_instant(user.get("statusChanged"))
    return Person(
        id=user["id"],
        name=f"{profile.get('firstName', '')} {profile.get('lastName', '')}".strip(),
        email=profile.get("email", ""),
        status="active" if status == "active" else status,
        attributes={
            # Every scalar profile field, for rules and the person pane.
            **{k: v for k, v in profile.items()
               if isinstance(v, (str, int, float, bool)) and k not in ("login", "email")},
            "department": profile.get("department"),
            "jobLevel": profile.get("jobLevel"),
            "region": profile.get("region"),
            "workerType": profile.get("workerType", profile.get("employeeType")),
        },
        raw=raw_json(user),
        status_changed=changed,
    )


def push_choices(connector: OktaConnector, tools: Sequence[str]) -> dict[str, Any]:
    """M14: Okta's active apps (Group Push apps first) and the proposed app for each tool."""
    from .client import OktaConnector

    apps = connector._active_apps()
    options = []
    for app in apps:
        if not app.get("id"):
            continue
        pushes = "GROUP_PUSH" in (app.get("features") or [])
        options.append({"id": str(app["id"]), "label": str(app.get("label") or app.get("name") or app["id"]),
                        "hint": "Group Push on" if pushes else "Group Push off", "pushes": pushes})
    options.sort(key=lambda o: (not o["pushes"], str(o["label"]).lower()))
    proposed = {}
    for tool in tools:
        names = OktaConnector.PUSH_APP_NAMES.get(tool, ())
        match = next((a for a in apps if a.get("name") in names and a.get("id")), None)
        if match is not None:
            proposed[tool] = str(match["id"])
    return {"options": options, "proposed": proposed}


