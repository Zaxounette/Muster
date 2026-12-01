from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import ApiToken, AuthSession, User, utcnow

# Permission atoms are the contract. Routes check them, never roles.
PERMISSIONS: tuple[str, ...] = (
    "findings:read",
    "findings:write",
    "spec:read",
    "spec:write",
    "reconcile:run",
    "exports:read",
    "audit:read",
    "connectors:read",
    "connectors:test",
    "connectors:write",
    "users:read",
    "users:write",
    "settings:write",
    "api_tokens:write",
)

_VIEWER = {"findings:read", "spec:read"}
_RESPONDER = _VIEWER | {"findings:write"}
_OPERATOR = _RESPONDER | {"reconcile:run", "exports:read"}
_CONNECTOR_ADMIN = _VIEWER | {
    "connectors:read",
    "connectors:test",
    "connectors:write",
}
_TENANT_ADMIN = set(PERMISSIONS)

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset(_VIEWER),
    "responder": frozenset(_RESPONDER),
    "operator": frozenset(_OPERATOR),
    "auditor": frozenset(_VIEWER | {"audit:read", "exports:read", "users:read"}),
    "connector_admin": frozenset(_CONNECTOR_ADMIN),
    "tenant_admin": frozenset(_TENANT_ADMIN),
}

ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "responder": 2,
    "operator": 3,
    "auditor": 3,
    "connector_admin": 3,
    "tenant_admin": 10,
}

# Kept as a plain list for the CLI and tests: the built-in roles only.
ROLES: tuple[str, ...] = tuple(ROLE_PERMISSIONS)
BUILTIN_ROLES = frozenset(ROLE_PERMISSIONS)

# Built-in role catalog (maps role -> permission atoms).
Catalog = Mapping[str, frozenset[str]]


def role_catalog(db: Session | None = None) -> dict[str, frozenset[str]]:
    del db
    return dict(ROLE_PERMISSIONS)


def can_grant(principal: Principal, atoms: frozenset[str] | set[str]) -> bool:
    """True when the caller holds every atom: nobody gives more than they have."""
    return "*" in principal.permissions or set(atoms) <= principal.permissions


def normalize_role(role: str | None, default: str = "viewer", catalog: Catalog | None = None) -> str:
    known = ROLE_PERMISSIONS if catalog is None else catalog
    value = (role or "").strip().lower()
    if value in known:
        return value
    fallback = (default or "viewer").strip().lower()
    return fallback if fallback in known else "viewer"


def permission_set(role: str, catalog: Catalog | None = None) -> frozenset[str]:
    known = ROLE_PERMISSIONS if catalog is None else catalog
    return known.get(normalize_role(role, catalog=known), ROLE_PERMISSIONS["viewer"])


def role_rank(role: str, catalog: Catalog | None = None) -> int:
    """Built-in ranks as before; a custom role ranks by its atom count, below tenant_admin."""
    if role in ROLE_RANK:
        return ROLE_RANK[role]
    known = ROLE_PERMISSIONS if catalog is None else catalog
    return min(len(known.get(role, ())), ROLE_RANK["tenant_admin"] - 1)


def new_secret(bytes_count: int = 32) -> str:
    return secrets.token_urlsafe(bytes_count)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def secret_equal(given: str | bytes | None, expected: str | bytes | None) -> bool:
    """Constant-time equality for secrets from a request (#37).

    ``hmac.compare_digest`` raises TypeError on non-ASCII ``str``, so a
    crafted header turned into a server error; compare UTF-8 bytes instead.
    """
    if given is None or expected is None:
        return False
    a = given.encode("utf-8") if isinstance(given, str) else given
    b = expected.encode("utf-8") if isinstance(expected, str) else expected
    return hmac.compare_digest(a, b)


# #37: Argon2id (argon2-cffi, the OWASP first choice) in the standard PHC
# string format. OWASP's minimum: 19 MiB, 2 passes, 1 lane.
_ARGON2 = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1, hash_len=32, salt_len=16)

# Hashes made before #37: hashlib.scrypt in our own "scrypt$n$r$p$salt$digest"
# string. They still verify and are replaced on the next sign-in. Parameters
# from the stored string are bounded, so a changed row cannot ask for a huge cost.
_SCRYPT_MAX = {"n": 2**17, "r": 16, "p": 4}


def hash_password(password: str) -> str:
    """An Argon2id PHC string with a random salt."""
    return _ARGON2.hash(password)


def password_needs_rehash(encoded: str | None) -> bool:
    """True for a hash to replace after a correct sign-in: an old scrypt string, or weaker Argon2 settings."""
    if not encoded:
        return False
    if not encoded.startswith("$argon2"):
        return True
    try:
        return _ARGON2.check_needs_rehash(encoded)
    except InvalidHashError:
        return True


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    if encoded.startswith("$argon2"):
        try:
            return _ARGON2.verify(encoded, password)
        except (VerificationError, InvalidHashError):
            return False
    return _verify_legacy_scrypt(password, encoded)


def _verify_legacy_scrypt(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        cost = {"n": int(n), "r": int(r), "p": int(p)}
        if any(not 1 <= cost[k] <= _SCRYPT_MAX[k] for k in cost):
            return False
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_b64.encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=cost["n"], r=cost["r"], p=cost["p"], dklen=len(expected),
            maxmem=256 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller, independent of how they authenticated."""

    kind: str  # session | api_token | static | anonymous
    tenant: str
    role: str
    permissions: frozenset[str]
    user_id: str | None = None
    email: str = "anonymous"
    name: str = "Anonymous"
    session_id: str | None = None
    csrf_hash: str | None = None

    @property
    def authenticated(self) -> bool:
        return self.kind != "anonymous"

    def has(self, permission: str) -> bool:
        return "*" in self.permissions or permission in self.permissions


def anonymous_principal() -> Principal:
    # Legacy mode with no static tokens: the historical open API. Every
    # permission is granted so existing single-user installs keep working.
    return Principal(
        kind="anonymous",
        tenant=settings.tenant,
        role="anonymous",
        permissions=frozenset({"*"}),
    )


def _static_tokens() -> set[str]:
    return {token.strip() for token in settings.api_tokens.split(",") if token.strip()}


class OpenApiRefused(RuntimeError):
    """Legacy mode with no API token, and the open API is not allowed (#27)."""


OPEN_API_REFUSED = (
    "The API has no sign-in: MUSTER_AUTH_MODE=legacy and MUSTER_API_TOKENS is empty. "
    "Set MUSTER_API_TOKENS, use MUSTER_AUTH_MODE=team, or set MUSTER_ALLOW_OPEN_API=true "
    "for a local demo. Muster did not start."
)
OPEN_API_ALLOWED = (
    "MUSTER_ALLOW_OPEN_API=true: the API has no sign-in, so anyone who can reach "
    "this port has every permission."
)


def check_open_api() -> str | None:
    """Decide at startup whether an open API may serve (#27).

    Raises OpenApiRefused for legacy mode with no static token unless
    MUSTER_ALLOW_OPEN_API is set, whatever MUSTER_ENV says. Returns a warning to log
    when the open API is allowed, else None. A worker serves no HTTP.
    """
    if settings.mode == "worker" or settings.auth_mode != "legacy" or _static_tokens():
        return None
    if not settings.allow_open_api:
        raise OpenApiRefused(OPEN_API_REFUSED)
    return OPEN_API_ALLOWED


def _principal_for_user(
    user: User, *, kind: str, session: AuthSession | None = None, catalog: Catalog | None = None
) -> Principal:
    return Principal(
        kind=kind,
        tenant=user.tenant or settings.tenant,
        role=normalize_role(user.role, catalog=catalog),
        permissions=permission_set(user.role, catalog),
        user_id=user.id,
        email=user.email,
        name=user.name or user.email,
        session_id=session.id if session else None,
        csrf_hash=session.csrf_hash if session else None,
    )


def _session_is_live(auth_session: AuthSession, now: datetime) -> bool:
    if auth_session.revoked_at is not None:
        return False
    if auth_session.expires_at <= now:
        return False
    idle_limit = timedelta(minutes=max(1, settings.session_idle_minutes))
    return auth_session.last_seen_at + idle_limit > now


def load_session(db: Session, raw_token: str) -> tuple[AuthSession, User] | None:
    auth_session = db.scalar(
        select(AuthSession).where(AuthSession.token_hash == hash_secret(raw_token))
    )
    if auth_session is None:
        return None
    now = utcnow()
    if not _session_is_live(auth_session, now):
        return None
    user = db.get(User, auth_session.user_id)
    if user is None or user.disabled or user.tenant != settings.tenant:
        return None
    return auth_session, user


def touch_session(db: Session, auth_session: AuthSession) -> None:
    """Persist last-seen at most once a minute to avoid a write per request."""
    now = utcnow()
    if (now - auth_session.last_seen_at).total_seconds() < 60:
        return
    cutoff = now - timedelta(seconds=60)
    res = db.execute(
        update(AuthSession)
        .where(AuthSession.id == auth_session.id, AuthSession.last_seen_at <= cutoff)
        .values(last_seen_at=now)
    )
    if getattr(res, "rowcount", 0):
        auth_session.last_seen_at = now
        db.commit()


def get_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    """Resolve a caller from a static token, tenant API token, or session cookie.

    Order matters: explicit credentials win over a cookie, and an invalid
    explicit token is an error rather than a silent fall back to anonymous.
    """
    authorization = request.headers.get("authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        token = value.strip()
        if scheme.lower() != "bearer" or not token:
            raise _unauthorized("expected a bearer token")

        if any(secret_equal(token, candidate) for candidate in _static_tokens()):
            catalog = role_catalog(db)
            role = normalize_role(settings.api_token_role, default="tenant_admin", catalog=catalog)
            return Principal(
                kind="static",
                tenant=settings.tenant,
                role=role,
                permissions=permission_set(role, catalog),
                email="api-token",
                name="Static API token",
            )

        api_token = db.scalar(
            select(ApiToken).where(
                ApiToken.token_hash == hash_secret(token),
                ApiToken.tenant == settings.tenant,
            )
        )
        now = utcnow()
        if (
            api_token is None
            or api_token.revoked_at is not None
            or (api_token.expires_at is not None and api_token.expires_at <= now)
        ):
            raise _unauthorized("invalid token")
        catalog = role_catalog(db)
        token_role = normalize_role(api_token.role, default="viewer", catalog=catalog)
        principal = Principal(
            kind="api_token",
            tenant=api_token.tenant,
            role=token_role,
            permissions=permission_set(token_role, catalog),
            user_id=None,
            email=f"token:{api_token.id}",
            name=api_token.name,
        )
        if api_token.last_used_at is None or (
            now - api_token.last_used_at
        ).total_seconds() > 60:
            cutoff = now - timedelta(seconds=60)
            res = db.execute(
                update(ApiToken)
                .where(
                    ApiToken.id == api_token.id,
                    or_(ApiToken.last_used_at.is_(None), ApiToken.last_used_at <= cutoff),
                )
                .values(last_used_at=now)
            )
            if getattr(res, "rowcount", 0):
                from .audit import record

                api_token.last_used_at = now
                record(
                    db,
                    "token.used",
                    actor=principal,
                    target_type="api_token",
                    target_id=api_token.id,
                    detail={"name": api_token.name, "role": token_role},
                    request=request,
                )
                db.commit()
        return principal

    raw_session = request.cookies.get(settings.session_cookie_name)
    if raw_session:
        loaded = load_session(db, raw_session)
        if loaded is None:
            raise _unauthorized("invalid or expired session")
        auth_session, user = loaded
        touch_session(db, auth_session)
        return _principal_for_user(user, kind="session", session=auth_session,
                                   catalog=role_catalog(db))

    if settings.auth_mode == "legacy" and not _static_tokens():
        return anonymous_principal()

    raise _unauthorized("authentication required")


def require_permission(permission: str) -> Callable[..., Principal]:
    """Dependency factory. Default deny, 403 names the missing atom."""

    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"missing permission: {permission}",
            )
        return principal

    return dependency


def require_write(permission: str) -> Callable[..., Principal]:
    """Permission plus CSRF for cookie-authenticated writes.

    Bearer tokens (static or tenant API tokens) are not sent automatically by
    the browser, so they do not need a CSRF check. Session cookies do.
    """

    def dependency(
        request: Request,
        principal: Principal = Depends(require_permission(permission)),
    ) -> Principal:
        check_csrf(request, principal)
        return principal

    return dependency


def check_csrf(request: Request, principal: Principal) -> None:
    """A cookie session's write must echo its CSRF token (double submit, bound to the session)."""
    if principal.kind != "session":
        return
    header = request.headers.get("x-csrf-token") or ""
    cookie = request.cookies.get(settings.csrf_cookie_name) or ""
    if (
        not header
        or not cookie
        or not secret_equal(header, cookie)
        or not principal.csrf_hash
        or not secret_equal(hash_secret(header), principal.csrf_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid or missing CSRF token",
        )


def get_writer(request: Request, principal: Principal = Depends(get_principal)) -> Principal:
    """Q1: a write on the caller's own data (sessions, notifications): no atom, but CSRF."""
    check_csrf(request, principal)
    return principal


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


# Public helper used by login and account flows.
principal_for_user = _principal_for_user
