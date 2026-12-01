"""Sign-in throttle helpers (split from auth.py, #72)."""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import defaultdict
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .audit import new_id
from .config import settings
from .db import get_session_factory
from .models import LoginFailure, utcnow
from .security import hash_secret
from .textkeys import email_key

_FAILURE_WINDOW_SECONDS = 300
_FAILURE_LIMIT = 8
# Q1: password spraying from many addresses: a higher limit per account alone.
_ACCOUNT_FAILURE_LIMIT = 30
_MAX_FAILURE_KEYS = 10_000
_PRUNE_INTERVAL_SECONDS = 60.0
_PRUNE_BATCH_SIZE = 500
_last_db_prune: float = 0.0
_failures: dict[str, list[float]] = defaultdict(list)
_failures_lock = threading.Lock()


def _throttle_key(email: str, request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{email_key(email)}|{host}"


def _key_hash(key: str) -> str:
    secret = settings.secret_key
    if secret:
        return hmac.new(secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()
    return hash_secret(key)


def _is_throttled(key: str, limit: int = _FAILURE_LIMIT, *, db: Session | None = None) -> bool:
    if db is not None:
        cutoff = utcnow() - timedelta(seconds=_FAILURE_WINDOW_SECONDS)
        count = db.scalar(
            select(func.count())
            .select_from(LoginFailure)
            .where(
                LoginFailure.tenant == settings.tenant,
                LoginFailure.key_hash == _key_hash(key),
                LoginFailure.created_at > cutoff,
            )
        ) or 0
        return count >= limit
    now = time.monotonic()
    with _failures_lock:
        entries = _failures.get(key)
        if not entries:
            return False
        recent = [stamp for stamp in entries if now - stamp < _FAILURE_WINDOW_SECONDS]
        if recent:
            _failures[key] = recent
        else:
            _failures.pop(key, None)
        return len(recent) >= limit


def _note_failure(
    key: str, *, db: Session | None = None, max_keys: int | None = None, commit: bool = True
) -> None:
    global _last_db_prune
    if db is not None:
        now_dt = utcnow()
        mono_now = time.monotonic()
        should_prune = False
        with _failures_lock:
            if mono_now - _last_db_prune >= _PRUNE_INTERVAL_SECONDS:
                _last_db_prune = mono_now
                should_prune = True
        if should_prune:
            cutoff = now_dt - timedelta(seconds=_FAILURE_WINDOW_SECONDS)
            stale_ids = (
                select(LoginFailure.id)
                .where(LoginFailure.created_at <= cutoff)
                .limit(_PRUNE_BATCH_SIZE)
            )
            db.execute(delete(LoginFailure).where(LoginFailure.id.in_(stale_ids)))
        db.add(
            LoginFailure(
                id=new_id("lf_"),
                tenant=settings.tenant,
                key_hash=_key_hash(key),
                created_at=now_dt,
            )
        )
        if commit:
            db.commit()
        return
    cap = _MAX_FAILURE_KEYS if max_keys is None else max_keys
    mono_now = time.monotonic()
    with _failures_lock:
        if key not in _failures and len(_failures) >= cap:
            mono_cutoff = mono_now - _FAILURE_WINDOW_SECONDS
            stale = [
                k for k, stamps in _failures.items()
                if not any(s > mono_cutoff for s in stamps)
            ]
            for k in stale:
                _failures.pop(k, None)
            while len(_failures) >= cap:
                _failures.pop(next(iter(_failures)), None)
        _failures[key].append(mono_now)


def _clear_failures(key: str, *, db: Session | None = None, commit: bool = True) -> None:
    with _failures_lock:
        _failures.pop(key, None)
    if db is not None:
        db.execute(
            delete(LoginFailure).where(
                LoginFailure.tenant == settings.tenant,
                LoginFailure.key_hash == _key_hash(key),
            )
        )
        if commit:
            db.commit()


def reset_login_throttle() -> None:
    """Test hook: a process-wide / DB-wide throttle must not leak across cases."""
    global _last_db_prune
    with _failures_lock:
        _failures.clear()
        _last_db_prune = 0.0
    try:
        session = get_session_factory()()
    except Exception:
        return
    try:
        session.execute(delete(LoginFailure))
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()
