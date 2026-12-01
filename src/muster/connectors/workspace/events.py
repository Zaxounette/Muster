from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ...timeutil import parse_instant
from ..base import raw_json
from ..plugin import (
    ChangeEvent,
)


def log_activity(entry: dict[str, Any]) -> dict[str, Any]:
    """A Cloud Logging audit entry as a Reports activity: same event names and
    parameters; the id is the Reports id too, so switching sources does not
    duplicate events."""
    payload = entry.get("protoPayload") or {}
    metadata = payload.get("metadata") or {}
    return {
        "id": {"time": entry.get("timestamp") or "",
               "uniqueQualifier": (metadata.get("activityId") or {}).get("uniqQualifier")},
        "actor": {"email": (payload.get("authenticationInfo") or {}).get("principalEmail") or ""},
        "events": [{"type": e.get("eventType"), "name": e.get("eventName"), "parameters": e.get("parameter") or []}
                   for e in metadata.get("event") or []],
    }


def _workspace_events(activity: dict[str, Any], raw: str | None = None) -> list[ChangeEvent]:
    """One Reports activity can hold several events; keep those about groups or users."""
    when = (activity.get("id") or {}).get("time") or ""
    occurred = parse_instant(when) or datetime.now(UTC).replace(tzinfo=None)
    actor = (activity.get("actor") or {}).get("email") or ""
    unique = (activity.get("id") or {}).get("uniqueQualifier") or when
    out = []
    for index, event in enumerate(activity.get("events") or []):
        params = {p.get("name"): p.get("value") for p in event.get("parameters") or []}
        groups = tuple(v for k, v in params.items()
                       if k in ("GROUP_EMAIL", "NEW_VALUE", "OLD_VALUE", "group_id", "group_email")
                       and v and "@" in v)
        people = tuple(v for k, v in params.items()
                       if k in ("USER_EMAIL", "member_id", "member_email") and v)
        if not groups and not people:
            continue
        name = event.get("name") or "unknown"
        summary = name.replace("_", " ").lower()
        if people and groups:
            summary += f": {people[0]} in {groups[0]}"
        elif groups:
            summary += f": {groups[0]}"
        else:
            summary += f": {people[0]}"
        out.append(ChangeEvent(
            external_id=f"{unique}:{index}",
            occurred_at=occurred,
            actor=actor,
            action=name,
            summary=summary,
            groups=groups,
            people=people,
            raw=raw or raw_json(activity),
        ))
    return out

