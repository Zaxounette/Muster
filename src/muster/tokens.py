"""Tenant-wide API tokens (#85).

Tokens belong to the tenant, not to a user, so they keep working when their
creator leaves or is disabled. Only holders of ``api_tokens:write`` can list,
create, rotate, or revoke tokens.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import new_id, record
from .db import get_db
from .models import ApiToken, User, utcnow
from .security import (
    Principal,
    can_grant,
    hash_secret,
    new_secret,
    normalize_role,
    permission_set,
    require_permission,
    require_write,
    role_catalog,
)

router = APIRouter(prefix="/api/v1/tokens", tags=["tokens"])


def _creator_view(token: ApiToken, users_by_id: dict[str, User]) -> dict[str, Any]:
    user = users_by_id.get(token.user_id) if token.user_id else None
    if user is not None:
        status_value = "disabled" if user.disabled else "active"
        name = user.name or token.created_by_name or user.email
        email = user.email or token.created_by_email
    elif token.created_by_name or token.created_by_email:
        status_value = "removed"
        name = token.created_by_name or token.created_by_email
        email = token.created_by_email
    else:
        status_value = "system"
        name = "System"
        email = ""
    return {
        "id": token.user_id,
        "name": name,
        "email": email,
        "status": status_value,
    }


def _token_dict(token: ApiToken, users_by_id: dict[str, User]) -> dict[str, Any]:
    return {
        "id": token.id,
        "name": token.name,
        "prefix": token.prefix,
        "role": token.role,
        "created_by": _creator_view(token, users_by_id),
        "created_at": token.created_at,
        "last_used_at": token.last_used_at,
        "expires_at": token.expires_at,
        "revoked": token.revoked_at is not None,
    }


def _users_for_tokens(db: Session, rows: list[ApiToken]) -> dict[str, User]:
    user_ids = {row.user_id for row in rows if row.user_id}
    if not user_ids:
        return {}
    users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
    return {user.id: user for user in users}


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: str = Field(default="viewer", max_length=40)
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


class TokenRotate(BaseModel):
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


@router.get("")
def list_tokens(
    principal: Principal = Depends(require_permission("api_tokens:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = list(
        db.scalars(
            select(ApiToken)
            .where(ApiToken.tenant == principal.tenant)
            .order_by(ApiToken.revoked_at.is_(None).desc(), ApiToken.created_at.desc())
        ).all()
    )
    users_by_id = _users_for_tokens(db, rows)
    catalog = role_catalog(db)
    grantable = [
        role for role, atoms in catalog.items() if can_grant(principal, atoms)
    ]
    return {
        "tokens": [_token_dict(row, users_by_id) for row in rows],
        "roles": grantable,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_token(
    body: TokenCreate,
    request: Request,
    principal: Principal = Depends(require_write("api_tokens:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Q1: a token cannot mint another token, so a leaked token cannot outlive its revocation.
    if principal.kind not in ("session", "anonymous"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sign in to create an API token",
        )
    clean_name = body.name.strip()
    if not clean_name:
        raise HTTPException(status_code=422, detail="token name must not be blank")
    catalog = role_catalog(db)
    if body.role not in catalog:
        raise HTTPException(status_code=422, detail=f"unknown role: {body.role}")
    role = normalize_role(body.role, default="viewer", catalog=catalog)
    requested = permission_set(role, catalog)
    if not can_grant(principal, requested):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="token role exceeds your own permissions",
        )
    raw = "muster_tok_" + new_secret(32)
    now = utcnow()
    expires_at = (
        now + timedelta(days=body.expires_in_days)
        if body.expires_in_days is not None
        else None
    )
    token = ApiToken(
        id=new_id("tok_"),
        user_id=principal.user_id,
        created_by_name=principal.name,
        created_by_email=principal.email,
        tenant=principal.tenant,
        name=clean_name,
        prefix=raw[:14],
        token_hash=hash_secret(raw),
        role=role,
        created_at=now,
        expires_at=expires_at,
    )
    db.add(token)
    record(
        db,
        "token.create",
        actor=principal,
        target_type="api_token",
        target_id=token.id,
        detail={"name": token.name, "role": role, "days": body.expires_in_days},
        request=request,
    )
    db.commit()
    users_by_id = _users_for_tokens(db, [token])
    return {"token": _token_dict(token, users_by_id), "secret": raw}


@router.post("/{token_id}/rotate")
def rotate_token(
    token_id: str,
    request: Request,
    body: TokenRotate | None = None,
    principal: Principal = Depends(require_write("api_tokens:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if principal.kind not in ("session", "anonymous"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sign in to rotate an API token",
        )
    token = db.get(ApiToken, token_id)
    if token is None or token.tenant != principal.tenant:
        raise HTTPException(status_code=404, detail="token not found")
    if token.revoked_at is not None:
        raise HTTPException(status_code=409, detail="revoked tokens cannot be rotated")
    catalog = role_catalog(db)
    if not can_grant(principal, permission_set(token.role, catalog)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="token role exceeds your own permissions",
        )
    raw = "muster_tok_" + new_secret(32)
    now = utcnow()
    token.prefix = raw[:14]
    token.token_hash = hash_secret(raw)
    token.last_used_at = None
    if body and body.expires_in_days is not None:
        token.expires_at = now + timedelta(days=body.expires_in_days)
    elif token.expires_at is not None:
        token.expires_at = now + timedelta(days=90)
    record(
        db,
        "token.rotate",
        actor=principal,
        target_type="api_token",
        target_id=token.id,
        detail={"name": token.name, "role": token.role},
        request=request,
    )
    db.commit()
    users_by_id = _users_for_tokens(db, [token])
    return {"token": _token_dict(token, users_by_id), "secret": raw}


@router.delete("/{token_id}")
def revoke_token(
    token_id: str,
    request: Request,
    principal: Principal = Depends(require_write("api_tokens:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if principal.kind not in ("session", "anonymous"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sign in to revoke an API token",
        )
    token = db.get(ApiToken, token_id)
    if token is None or token.tenant != principal.tenant:
        raise HTTPException(status_code=404, detail="token not found")
    catalog = role_catalog(db)
    if not can_grant(principal, permission_set(token.role, catalog)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="token role exceeds your own permissions",
        )
    if token.revoked_at is None:
        token.revoked_at = utcnow()
        record(
            db,
            "token.revoke",
            actor=principal,
            target_type="api_token",
            target_id=token.id,
            detail={"name": token.name},
            request=request,
        )
        db.commit()
    return {"id": token.id, "revoked": True}
