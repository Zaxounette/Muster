from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .audit import client_ip, new_id, record
from .auth_throttle import (
    _ACCOUNT_FAILURE_LIMIT,
    _FAILURE_LIMIT,
    _FAILURE_WINDOW_SECONDS,
    _MAX_FAILURE_KEYS,
    _clear_failures,
    _failures,
    _failures_lock,
    _is_throttled,
    _key_hash,
    _throttle_key,
    reset_login_throttle,
)
from .auth_throttle import (
    _note_failure as _throttle_note_failure,
)
from .config import settings
from .db import get_db
from .models import AuthSession, User, utcnow
from .security import (
    Catalog,
    check_csrf,
    hash_password,
    hash_secret,
    load_session,
    new_secret,
    normalize_role,
    password_needs_rehash,
    principal_for_user,
    role_catalog,
    verify_password,
)
from .textkeys import email_key

log = logging.getLogger("muster.auth")


def _note_failure(
    key: str, *, db: Session | None = None, max_keys: int | None = None, commit: bool = True
) -> None:
    _throttle_note_failure(
        key,
        db=db,
        max_keys=_MAX_FAILURE_KEYS if max_keys is None else max_keys,
        commit=commit,
    )


router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

__all__ = [
    "_ACCOUNT_FAILURE_LIMIT",
    "_FAILURE_LIMIT",
    "_FAILURE_WINDOW_SECONDS",
    "_MAX_FAILURE_KEYS",
    "_clear_failures",
    "_failures",
    "_failures_lock",
    "_is_throttled",
    "_key_hash",
    "_note_failure",
    "_throttle_key",
    "find_user_by_email",
    "reset_login_throttle",
]


def find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalars(
        select(User).where(User.tenant == settings.tenant, User.email == email_key(email))
    ).first()


# ---------------------------------------------------------------- passwords

_dummy_password_hash: str | None = None


def _dummy_hash() -> str:
    """A real hash so unknown emails take the same time as known ones."""
    global _dummy_password_hash
    if _dummy_password_hash is None:
        _dummy_password_hash = hash_password(new_secret(24))
    return _dummy_password_hash


# ---------------------------------------------------------------- sessions


def create_session(
    db: Session, user: User, request: Request
) -> tuple[AuthSession, str, str]:
    raw = new_secret(32)
    csrf = new_secret(32)
    now = utcnow()
    auth_session = AuthSession(
        id=new_id("ses_"),
        user_id=user.id,
        token_hash=hash_secret(raw),
        csrf_hash=hash_secret(csrf),
        user_agent=request.headers.get("user-agent", "")[:400],
        ip=client_ip(request),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(minutes=max(1, settings.session_absolute_minutes)),
    )
    db.add(auth_session)
    return auth_session, raw, csrf


def attach_session_cookies(response: Response, raw: str, csrf: str) -> None:
    max_age = max(1, settings.session_absolute_minutes) * 60
    response.set_cookie(
        settings.session_cookie_name,
        raw,
        max_age=max_age,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        csrf,
        max_age=max_age,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    for name in (settings.session_cookie_name, settings.csrf_cookie_name):
        response.delete_cookie(name, path="/")


def user_dict(user: User, catalog: Catalog | None = None) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": normalize_role(user.role, catalog=catalog),
        "source": user.source,
        "disabled": user.disabled,
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }


MIN_PASSWORD_LENGTH = 12


def create_local_user(
    db: Session,
    *,
    email: str,
    password: str,
    role: str = "tenant_admin",
    name: str = "",
) -> User:
    """Create a local account. Used by the CLI and the first-boot bootstrap."""
    email = email_key(email)
    if "@" not in email:
        raise ValueError("a valid email address is required")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if find_user_by_email(db, email) is not None:
        raise ValueError(f"a user with email {email} already exists")
    role = normalize_role(role, default="viewer")
    user = User(
        id=new_id("usr_"),
        tenant=settings.tenant,
        email=email,
        name=name.strip()[:160],
        role=role,
        source="local",
        password_hash=hash_password(password),
    )
    db.add(user)
    return user


def ensure_bootstrap_admin(db: Session) -> User | None:
    """Create the first admin from MUSTER_BOOTSTRAP_ADMIN_* only on an empty DB."""
    if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
        return None
    total, _ = _user_counts(db)
    if total:
        return None
    try:
        user = create_local_user(
            db,
            email=settings.bootstrap_admin_email,
            password=settings.bootstrap_admin_password,
            role="tenant_admin",
            name="Bootstrap admin",
        )
    except ValueError as exc:
        log.error("cannot create bootstrap admin: %s", exc)
        return None
    db.flush()
    record(
        db,
        "admin.bootstrap",
        actor_email=user.email,
        target_type="user",
        target_id=user.id,
        detail={"role": user.role, "source": "environment"},
    )
    db.commit()
    log.warning(
        "created bootstrap admin %s from MUSTER_BOOTSTRAP_ADMIN_*; rotate the "
        "password and remove these variables",
        user.email,
    )
    return user


# ---------------------------------------------------------------- local login


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


def _audit_login_failure(db: Session, request: Request, email: str, reason: str) -> None:
    record(
        db,
        "auth.login_failed",
        actor_email=email[:320] or "unknown",
        target_type="user",
        target_id=None,
        detail={"method": "local", "reason": reason},
        request=request,
    )
    db.commit()


def _refuse_if_throttled(key: str, account_key: str, *, db: Session | None = None) -> None:
    if _is_throttled(key, db=db) or _is_throttled(account_key, _ACCOUNT_FAILURE_LIMIT, db=db):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many failed sign-in attempts; wait a few minutes",
            headers={"Retry-After": str(_FAILURE_WINDOW_SECONDS)},
        )


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Local email/password login."""
    email = email_key(body.email)
    key = _throttle_key(email, request)
    account_key = f"{email}|*"
    _refuse_if_throttled(key, account_key, db=db)

    user = find_user_by_email(db, email)
    if user is None or user.disabled or not user.password_hash:
        # Unknown and disabled accounts still pay for a password verification (no timing oracle).
        verify_password(body.password, _dummy_hash())
        valid = False
    else:
        valid = verify_password(body.password, user.password_hash)
    if not valid or user is None:
        _note_failure(key, db=db, commit=False)
        _note_failure(account_key, db=db, commit=False)
        _audit_login_failure(db, request, email, "invalid credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid email or password",
        )

    _clear_failures(key, db=db, commit=False)
    _clear_failures(account_key, db=db, commit=False)
    return _start_session(db, user, request, response, body.password, "local")


def _start_session(
    db: Session,
    user: User,
    request: Request,
    response: Response,
    password: str,
    method: str,
    audit_action: str = "auth.login",
) -> dict[str, Any]:
    if password_needs_rehash(user.password_hash):
        # #37: an old scrypt hash (or weaker Argon2 settings) becomes Argon2id now that we have the password.
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    auth_session, raw, csrf = create_session(db, user, request)
    record(
        db,
        audit_action,
        actor=principal_for_user(user, kind="session", session=auth_session),
        target_type="user",
        target_id=user.id,
        detail={"method": method},
        request=request,
    )
    db.commit()
    attach_session_cookies(response, raw, csrf)
    return {
        "user": user_dict(user, role_catalog(db)),
        "session_id": auth_session.id,
        "csrf_token": csrf,
    }


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> None:
    raw = request.cookies.get(settings.session_cookie_name)
    if raw:
        loaded = load_session(db, raw)
        if loaded is not None:
            auth_session, user = loaded
            principal = principal_for_user(user, kind="session", session=auth_session)
            check_csrf(request, principal)
            auth_session.revoked_at = utcnow()
            record(
                db,
                "auth.logout",
                actor=principal,
                target_type="user",
                target_id=user.id,
                request=request,
            )
            db.commit()
    clear_session_cookies(response)


# ---------------------------------------------------------------- public config


def _user_counts(db: Session) -> tuple[int, int]:
    total = db.scalar(select(func.count()).select_from(User)) or 0
    local = (
        db.scalar(
            select(func.count()).select_from(User).where(User.source == "local")
        )
        or 0
    )
    return int(total), int(local)


@router.get("/config")
def auth_config(db: Session = Depends(get_db)) -> dict[str, Any]:
    total, local = _user_counts(db)
    return {
        "auth_mode": settings.auth_mode,
        "local_login": local > 0,
        "setup_required": settings.auth_mode == "team" and total == 0,
        "static_tokens": bool(settings.api_tokens.strip()),
    }
