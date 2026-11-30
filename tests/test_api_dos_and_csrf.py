"""Failing-first regression tests for #120 (auth DoS) and #127 (API hardening)."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from muster import auth as auth_module
from muster.auth import create_local_user, reset_login_throttle
from muster.config import settings
from muster.db import get_session_factory
from muster.main import app

PASSWORD = "correct horse battery staple"


def _csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get(settings.csrf_cookie_name) or ""}


def test_login_throttle_dict_is_bounded(monkeypatch):
    reset_login_throttle()
    monkeypatch.setattr(auth_module, "_MAX_FAILURE_KEYS", 50, raising=False)
    for i in range(120):
        auth_module._note_failure(f"user{i}@example.com|127.0.0.1")
    with auth_module._failures_lock:
        assert len(auth_module._failures) <= 50


def test_readyz_does_not_leak_raw_database_exception(monkeypatch):
    def broken_factory():
        raise RuntimeError("psycopg.OperationalError: password authentication failed for host 10.0.0.5")

    with TestClient(app) as client:
        monkeypatch.setattr("muster.main.get_session_factory", broken_factory)
        resp = client.get("/readyz")
        assert resp.status_code == 503
        body = resp.json()
        assert body["detail"] == "database unavailable"
        assert "10.0.0.5" not in resp.text and "password" not in resp.text


def test_logout_and_preview_endpoints_require_csrf_for_sessions(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "team")
    monkeypatch.setattr(settings, "api_tokens", "")
    reset_login_throttle()

    db = get_session_factory()()
    email = f"spec-{uuid.uuid4().hex[:6]}@example.com"
    create_local_user(db, email=email, password=PASSWORD, role="tenant_admin")
    db.commit()
    db.close()

    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
        assert client.post("/api/v1/spec/preview", json={"proposed": "tenant: acme\nbaselines: []"}).status_code == 403
        assert client.post("/api/v1/baselines/support-l1/preview", json={"when": "true", "grant": []}).status_code == 403
        assert client.post("/api/v1/auth/logout").status_code == 403
        assert client.post("/api/v1/auth/logout", headers=_csrf(client)).status_code == 204


def test_ack_and_mute_note_fields_have_max_length():
    with TestClient(app) as client:
        too_long = "x" * 4001
        assert client.post("/api/v1/findings/f-1/acknowledge", json={"note": too_long}).status_code == 422
        assert client.post("/api/v1/findings/f-1/mute", json={"minutes": 60, "note": too_long}).status_code == 422
