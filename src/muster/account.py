from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .audit import event_dict, record
from .config import settings, tenant_display_name
from .db import get_db
from .models import AuthSession, User, utcnow
from .security import (
    Principal,
    get_principal,
    get_writer,
    require_permission,
    role_catalog,
)

router = APIRouter(prefix="/api/v1", tags=["account"])


def _require_user(principal: Principal) -> str:
    if principal.user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="sign in to manage account settings",
        )
    return principal.user_id


def _user_for(db: Session, principal: Principal) -> User:
    user_id = _require_user(principal)
    user = db.get(User, user_id)
    if user is None or user.disabled:
        raise HTTPException(status_code=401, detail="account is unavailable")
    return user


def _session_dict(auth_session: AuthSession, current_id: str | None) -> dict[str, Any]:
    return {
        "id": auth_session.id,
        "created_at": auth_session.created_at,
        "last_seen_at": auth_session.last_seen_at,
        "expires_at": auth_session.expires_at,
        "user_agent": auth_session.user_agent,
        "ip": auth_session.ip,
        "current": auth_session.id == current_id,
    }


def _active_sessions(db: Session, user_id: str) -> list[AuthSession]:
    now = utcnow()
    idle_cutoff = now - timedelta(minutes=max(1, settings.session_idle_minutes))
    rows = db.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
            AuthSession.last_seen_at > idle_cutoff,
        )
        .order_by(AuthSession.last_seen_at.desc())
    ).all()
    return list(rows)


# ---------------------------------------------------------------- profile

@router.get("/me")
def me(
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = db.get(User, principal.user_id) if principal.user_id else None
    return {
        "authenticated": principal.authenticated,
        "kind": principal.kind,
        "user": {
            "id": principal.user_id,
            "email": principal.email,
            "name": principal.name,
            "role": principal.role,
            "source": user.source if user else "anonymous",
            "last_login_at": user.last_login_at if user else None,
        },
        "tenant": principal.tenant,
        "tenant_name": tenant_display_name(principal.tenant),
        "role": principal.role,
        "permissions": sorted(principal.permissions),
        "session_id": principal.session_id,
        "auth_mode": settings.auth_mode,
        # The roles a new API token can have: never more than the caller holds.
        "roles": [role for role, atoms in role_catalog(db).items()
                  if "*" in principal.permissions or atoms <= principal.permissions],
    }


# ---------------------------------------------------------------- sessions

@router.get("/me/sessions")
def list_sessions(
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = _user_for(db, principal)
    rows = _active_sessions(db, user.id)
    return {
        "sessions": [_session_dict(row, principal.session_id) for row in rows],
        "idle_minutes": settings.session_idle_minutes,
        "absolute_minutes": settings.session_absolute_minutes,
    }


@router.post("/me/sessions/revoke-all")
def revoke_all_sessions(
    request: Request,
    response: Response,
    body: dict[str, Any] | None = None,
    principal: Principal = Depends(get_writer),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = _user_for(db, principal)
    keep_current = True if body is None else bool(body.get("keep_current", True))
    revoked = 0
    now = utcnow()
    for auth_session in _active_sessions(db, user.id):
        if keep_current and auth_session.id == principal.session_id:
            continue
        auth_session.revoked_at = now
        revoked += 1
    record(
        db,
        "session.revoke_all",
        actor=principal,
        target_type="user",
        target_id=user.id,
        detail={"revoked": revoked, "kept_current": keep_current},
        request=request,
    )
    db.commit()
    if not keep_current:
        from .auth import clear_session_cookies

        clear_session_cookies(response)
    return {"revoked": revoked, "kept_current": keep_current}


@router.post("/me/sessions/{session_id}/revoke")
def revoke_session(
    session_id: str,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_writer),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = _user_for(db, principal)
    auth_session = db.get(AuthSession, session_id)
    if auth_session is None or auth_session.user_id != user.id:
        raise HTTPException(status_code=404, detail="session not found")
    if auth_session.revoked_at is None:
        auth_session.revoked_at = utcnow()
        record(
            db,
            "session.revoke",
            actor=principal,
            target_type="session",
            target_id=auth_session.id,
            detail={"current": auth_session.id == principal.session_id},
            request=request,
        )
        db.commit()
    if auth_session.id == principal.session_id:
        from .auth import clear_session_cookies

        clear_session_cookies(response)
    return {"id": auth_session.id, "revoked": True}


# ---------------------------------------------------------------- audit

def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/audit")
def read_audit(
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
    action: str | None = None,
    actor: str | None = None,
    target_type: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    from .models import AuditEvent

    stmt = select(AuditEvent).where(AuditEvent.tenant == principal.tenant)
    if action:
        stmt = stmt.where(AuditEvent.action.ilike(f"{_escape_like(action)}%", escape="\\"))
    if actor:
        stmt = stmt.where(AuditEvent.actor_email.ilike(f"%{_escape_like(actor)}%", escape="\\"))
    if target_type:
        stmt = stmt.where(AuditEvent.target_type == target_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return {"total": total, "limit": limit, "offset": offset, "events": [event_dict(row) for row in rows]}
