from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from .config import settings
from .models import AuditEvent, utcnow
from .security import Principal


def new_id(prefix: str) -> str:
    """Opaque id for rows whose security depends on unpredictability."""
    return f"{prefix}{secrets.token_hex(12)}"


def client_ip(request: Request | None) -> str:
    if request is None:
        return ""
    # Q1: never read X-Forwarded-For here: any client can set it (and the
    # left-most entry is the client's own claim). Behind a proxy, run uvicorn
    # with --proxy-headers --forwarded-allow-ips=<proxy> so the peer is right.
    return (request.client.host if request.client else "")[:64]


def record(
    db: Session,
    action: str,
    *,
    actor: Principal | None = None,
    actor_email: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
    request: Request | None = None,
) -> AuditEvent:
    """Add an audit row to the session. The caller owns the commit.

    Keeping the caller in charge makes "state change + audit" atomic: either
    both land or neither does.
    """
    event = AuditEvent(
        id=new_id("aud_"),
        tenant=(actor.tenant if actor else settings.tenant),
        actor_id=actor.user_id if actor else None,
        actor_email=(actor.email if actor else (actor_email or "system"))[:320],
        action=action[:80],
        target_type=(target_type or None),
        target_id=(target_id[:220] if target_id else None),
        detail=json.dumps(detail or {}, separators=(",", ":"), sort_keys=True),
        ip=client_ip(request),
        user_agent=(request.headers.get("user-agent", "")[:400] if request else ""),
        created_at=utcnow(),
    )
    db.add(event)
    return event


def event_dict(event: AuditEvent) -> dict[str, Any]:
    try:
        detail = json.loads(event.detail) if event.detail else {}
    except ValueError:
        detail = {"raw": event.detail}
    return {
        "id": event.id,
        "actor_id": event.actor_id,
        "actor_email": event.actor_email,
        "action": event.action,
        "target_type": event.target_type,
        "target_id": event.target_id,
        "detail": detail,
        "ip": event.ip,
        "user_agent": event.user_agent,
        "created_at": event.created_at,
    }
