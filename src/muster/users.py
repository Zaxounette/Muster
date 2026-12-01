"""Local users and roles in the product (Core)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .audit import record
from .config import settings
from .db import get_db
from .models import AuthSession, User, utcnow
from .security import (
    Catalog,
    Principal,
    can_grant,
    normalize_role,
    permission_set,
    require_permission,
    require_write,
    role_catalog,
)
from .timeutil import iso_z as _iso

router = APIRouter(prefix="/api/v1/users", tags=["users"])


def _active_session_counts(db: Session) -> dict[str, int]:
    now = utcnow()
    idle_cutoff = now - timedelta(minutes=max(1, settings.session_idle_minutes))
    rows = db.execute(
        select(AuthSession.user_id, func.count())
        .where(AuthSession.revoked_at.is_(None), AuthSession.expires_at > now,
               AuthSession.last_seen_at > idle_cutoff)
        .group_by(AuthSession.user_id)
    ).all()
    return dict(rows)


def _user_view(user: User, me: Principal, sessions: dict[str, int],
               catalog: Catalog) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": normalize_role(user.role, catalog=catalog),
        "role_source": user.role_source or "admin",
        "sign_in": "local",
        "linked": True,
        "disabled": user.disabled,
        "created_at": _iso(user.created_at),
        "last_login_at": _iso(user.last_login_at),
        "sessions": sessions.get(user.id, 0),
        "is_me": user.id == me.user_id,
    }


def _user_or_404(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None or user.tenant != settings.tenant:
        raise HTTPException(status_code=404, detail="user not found")
    return user


MORE_ACCESS = "This person has permissions that you do not have. Ask a tenant admin."


def _guard_target(db: Session, principal: Principal, user: User) -> None:
    """Q4 (#9): nobody acts on a person who holds atoms they do not hold."""
    if not can_grant(principal, permission_set(user.role, role_catalog(db))):
        raise HTTPException(status_code=403, detail=MORE_ACCESS)


def _other_enabled_admins(db: Session, user: User) -> int:
    stmt = (
        select(User.id)
        .where(
            User.tenant == settings.tenant,
            User.role == "tenant_admin",
            User.disabled.is_(False),
        )
        .order_by(User.id)
        .with_for_update()
    )
    admin_ids = db.scalars(stmt).all()
    return sum(1 for uid in admin_ids if uid != user.id)


def _revoke_sessions(db: Session, user: User) -> int:
    now = utcnow()
    count = 0
    for row in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id,
                                                    AuthSession.revoked_at.is_(None))):
        row.revoked_at = now
        count += 1
    return count


@router.get("")
def list_users(db: Session = Depends(get_db),
               principal: Principal = Depends(require_permission("users:read"))) -> dict[str, Any]:
    sessions = _active_session_counts(db)
    catalog = role_catalog(db)
    users = db.scalars(select(User).where(User.tenant == settings.tenant)
                       .order_by(User.disabled, func.lower(User.email))).all()
    return {
        "users": [_user_view(u, principal, sessions, catalog) for u in users],
        "roles": list(catalog),
        # Roles this person may give: only roles whose atoms they hold.
        "assignable": [r for r, atoms in catalog.items() if can_grant(principal, atoms)],
        "auth_mode": settings.auth_mode,
        "can_write": principal.has("users:write"),
    }


class UserChange(BaseModel):
    role: str | None = Field(default=None, max_length=32)
    disabled: bool | None = None


@router.patch("/{user_id}")
def change_user(user_id: str, body: UserChange, request: Request, db: Session = Depends(get_db),
                principal: Principal = Depends(require_write("users:write"))) -> dict[str, Any]:
    user = _user_or_404(db, user_id)
    is_me = user.id == principal.user_id
    catalog = role_catalog(db)
    if body.role is not None or body.disabled is not None:
        _guard_target(db, principal, user)

    if body.role is not None and body.role != user.role:
        if body.role not in catalog:
            raise HTTPException(status_code=422, detail=f"unknown role: {body.role}")
        if not can_grant(principal, catalog[body.role]):
            raise HTTPException(status_code=403, detail="You cannot give a role with permissions that you do not have.")
        if is_me:
            raise HTTPException(status_code=409, detail="You cannot change your own role. Ask another tenant admin.")
        if user.role == "tenant_admin" and not user.disabled and _other_enabled_admins(db, user) == 0:
            raise HTTPException(status_code=409, detail="This is the last tenant admin. Make another person a "
                                                        "tenant admin first.")
        previous = user.role
        user.role = body.role
        user.role_source = "admin"
        record(db, "user.role_change", actor=principal, target_type="user", target_id=user.id,
               detail={"from": previous, "to": user.role, "via": "product"}, request=request)

    if body.disabled is not None and body.disabled != user.disabled:
        if body.disabled:
            if is_me:
                raise HTTPException(status_code=409, detail="You cannot disable your own account.")
            if user.role == "tenant_admin" and _other_enabled_admins(db, user) == 0:
                raise HTTPException(status_code=409, detail="This is the last tenant admin. Make another person a "
                                                            "tenant admin first.")
            user.disabled = True
            ended = _revoke_sessions(db, user)
            record(db, "user.disabled", actor=principal, target_type="user", target_id=user.id,
                   detail={"sessions_ended": ended}, request=request)
        else:
            user.disabled = False
            record(db, "user.enabled", actor=principal, target_type="user", target_id=user.id,
                   detail={}, request=request)

    db.commit()
    return _user_view(user, principal, _active_session_counts(db), catalog)


@router.post("/{user_id}/sessions/revoke-all")
def end_sessions(user_id: str, request: Request, db: Session = Depends(get_db),
                 principal: Principal = Depends(require_write("users:write"))) -> dict[str, Any]:
    user = _user_or_404(db, user_id)
    if user.id == principal.user_id:
        raise HTTPException(status_code=409, detail="To end your own sessions, use your account menu.")
    _guard_target(db, principal, user)
    count = _revoke_sessions(db, user)
    record(db, "user.sessions_revoked", actor=principal, target_type="user", target_id=user.id,
           detail={"count": count}, request=request)
    db.commit()
    return {"revoked": count}
