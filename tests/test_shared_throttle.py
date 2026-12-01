"""Failing-first tests for #6: database-backed shared sign-in throttle across API replicas."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from muster import auth as auth_module
from muster.auth import create_local_user, reset_login_throttle
from muster.config import settings
from muster.db import get_session_factory
from muster.main import app
from muster.models import utcnow

PASSWORD = "correct horse battery staple"


def _setup_team(monkeypatch) -> str:
    monkeypatch.setattr(settings, "auth_mode", "team")
    monkeypatch.setattr(settings, "api_tokens", "")
    reset_login_throttle()
    email = f"throttle-{uuid.uuid4().hex[:8]}@example.com"
    db = get_session_factory()()
    create_local_user(db, email=email, password=PASSWORD, role="viewer")
    db.commit()
    db.close()
    return email


def test_two_replicas_share_login_throttle_and_clear_on_success(monkeypatch):
    email = _setup_team(monkeypatch)

    with TestClient(app) as client:
        # Simulate alternating between Replica A and Replica B by wiping in-memory
        # _failures between requests: the shared DB throttle must still enforce 8.
        for _ in range(auth_module._FAILURE_LIMIT):
            auth_module._failures.clear()
            resp = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
            assert resp.status_code == 401

        auth_module._failures.clear()
        blocked = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
        assert blocked.status_code == 429

        # Once expired, old rows are ignored/pruned and sign-in succeeds, clearing the key.
        from muster.models import LoginFailure

        db = get_session_factory()()
        for row in db.query(LoginFailure).all():
            row.created_at = utcnow() - timedelta(seconds=auth_module._FAILURE_WINDOW_SECONDS + 10)
        db.commit()
        db.close()

        ok = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        assert ok.status_code == 200


def test_two_replicas_share_per_account_password_spraying_limit(monkeypatch):
    email = _setup_team(monkeypatch)
    hosts = iter(f"10.1.0.{n}" for n in range(1, 100))
    monkeypatch.setattr(auth_module, "_throttle_key", lambda e, r: f"{e.lower()}|{next(hosts)}")

    with TestClient(app) as client:
        for _ in range(auth_module._ACCOUNT_FAILURE_LIMIT):
            auth_module._failures.clear()
            resp = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
            assert resp.status_code == 401

        auth_module._failures.clear()
        blocked = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
        assert blocked.status_code == 429


def test_login_failure_table_hashes_keys_without_raw_email_or_ip(monkeypatch):
    email = _setup_team(monkeypatch)
    from muster.models import LoginFailure

    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"}).status_code == 401

    db = get_session_factory()()
    rows = db.query(LoginFailure).all()
    db.close()
    assert len(rows) >= 2
    assert all(email not in row.key_hash and "testclient" not in row.key_hash for row in rows)
