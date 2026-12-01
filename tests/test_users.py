"""Users screen (Core local accounts)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_access import PASSWORD, csrf, make_user, sign_in, team, unique_email  # noqa: F401

from muster.config import settings
from muster.db import get_session_factory
from muster.main import app
from muster.models import AuditEvent, User


def _admin_client(email: str) -> TestClient:
    client = TestClient(app)
    client.__enter__()
    sign_in(client, email, PASSWORD)
    return client


def _patch(client: TestClient, user_id: str, body: dict):
    return client.patch(f"/api/v1/users/{user_id}", json=body, headers={"X-CSRF-Token": csrf(client)})


def _id_of(email: str) -> str:
    db = get_session_factory()()
    try:
        return db.scalar(select(User.id).where(User.email == email))
    finally:
        db.close()


def test_users_need_users_read_and_writes_need_users_write(team):
    viewer, _ = make_user("viewer")
    auditor, _ = make_user("auditor")
    with TestClient(app) as client:
        sign_in(client, viewer)
        assert client.get("/api/v1/users").status_code == 403
    with TestClient(app) as client:
        sign_in(client, auditor)
        body = client.get("/api/v1/users").json()
        assert body["can_write"] is False
        assert any(u["email"] == auditor and u["is_me"] for u in body["users"])
        target = _id_of(viewer)
        assert _patch(client, target, {"role": "operator"}).status_code == 403


def test_guards_own_role_and_self_disable(team):
    admin, _ = make_user("tenant_admin")
    client = _admin_client(admin)
    try:
        me = _id_of(admin)
        # Nobody changes their own role or disables themselves.
        assert _patch(client, me, {"role": "viewer"}).status_code == 409
        assert _patch(client, me, {"disabled": True}).status_code == 409
    finally:
        client.__exit__(None, None, None)


def test_last_admin_cannot_lose_the_role():
    from fastapi import HTTPException

    from muster import users as users_module

    class Me:
        user_id = "someone-else"
        permissions = frozenset({"*"})

        def has(self, _):
            return True

    db = get_session_factory()()
    try:
        lone = User(id="usr_lone_" + uuid.uuid4().hex[:8], tenant=settings.tenant, email=unique_email("lone"),
                    role="tenant_admin", role_source="admin", source="local")
        db.add(lone)
        db.commit()
        original = users_module._other_enabled_admins
        users_module._other_enabled_admins = lambda _db, _user: 0
        try:
            with pytest.raises(HTTPException) as exc:
                users_module.change_user(lone.id, users_module.UserChange(role="viewer"), _FakeRequest(), db, Me())
            assert exc.value.status_code == 409 and "last tenant admin" in exc.value.detail
            with pytest.raises(HTTPException):
                users_module.change_user(lone.id, users_module.UserChange(disabled=True), _FakeRequest(), db, Me())
        finally:
            users_module._other_enabled_admins = original
    finally:
        db.rollback()
        db.close()


class _FakeRequest:
    headers: dict = {}
    client = None
    url = type("U", (), {"path": "/api/v1/users"})()


def test_role_change_and_disable_are_audited_and_disable_ends_access(team):
    admin, _ = make_user("tenant_admin")
    person, _ = make_user("operator")
    client = _admin_client(admin)
    try:
        # Tenant-wide API token created by an admin survives another user's disable.
        token = client.post(
            "/api/v1/tokens",
            json={"name": "ci", "role": "viewer"},
            headers={"X-CSRF-Token": csrf(client)},
        ).json()["secret"]
        pid = _id_of(person)
        changed = _patch(client, pid, {"role": "viewer"})
        assert changed.status_code == 200 and changed.json()["role_source"] == "admin"

        disabled = _patch(client, pid, {"disabled": True})
        assert disabled.status_code == 200 and disabled.json()["disabled"] is True
        with TestClient(app) as person_client:
            assert person_client.post("/api/v1/auth/login", json={"email": person, "password": PASSWORD}).status_code == 401
        with TestClient(app) as api_client:
            assert api_client.get("/api/v1/overview", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert _patch(client, pid, {"disabled": False}).json()["disabled"] is False

        db = get_session_factory()()
        actions = {e.action for e in db.scalars(select(AuditEvent).where(AuditEvent.target_id == pid))}
        db.close()
        assert {"user.role_change", "user.disabled", "user.enabled"} <= actions
    finally:
        client.__exit__(None, None, None)
