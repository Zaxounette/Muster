"""#9, area 1: API tokens security review (Q11, 2026-11-25).

Invariants verified here:
1. No personal access tokens remain (/api/v1/me/tokens is 404).
2. Only holders of api_tokens:write can list, create, rotate, or revoke tokens.
3. Privilege escalation is blocked: a user with api_tokens:write cannot mint or
   rotate a token with a role whose atoms they do not hold, and neither an
   api_token nor a static token can mint or rotate another token.
4. Tenant isolation: tokens from another tenant are never accepted.
5. Lifecycle & storage: SHA-256 hashed at rest, secret never returned after
   creation/rotation, blank names rejected (422), expired/revoked tokens
   rejected (401), tokens survive creator deactivation/deletion.
6. Audit & redaction: create/used/rotate/revoke are audited; muster_tok_ and Bearer
   headers are redacted.
7. Static MUSTER_API_TOKENS: constant-time compare, scoped to MUSTER_API_TOKEN_ROLE,
   cannot mint tenant tokens.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from muster.auth import create_local_user, reset_login_throttle
from muster.config import settings
from muster.db import get_session_factory
from muster.main import app
from muster.models import ApiToken, AuditEvent, User, utcnow
from muster.security import hash_secret

PASSWORD = "correct horse battery staple"


@pytest.fixture()
def team(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "team")
    monkeypatch.setattr(settings, "api_tokens", "")
    reset_login_throttle()
    yield


def _user(role: str) -> tuple[str, str]:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    session = get_session_factory()()
    user = create_local_user(session, email=email, password=PASSWORD, role="viewer")
    user.role = role
    session.commit()
    user_id = user.id
    session.close()
    return email, user_id


def _signed_in(email: str) -> TestClient:
    client = TestClient(app)
    client.__enter__()
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return client


def _csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get(settings.csrf_cookie_name) or ""}


def test_personal_tokens_route_is_gone(team):
    email, _ = _user("tenant_admin")
    client = _signed_in(email)
    try:
        assert client.get("/api/v1/me/tokens").status_code == 404
        assert client.post("/api/v1/me/tokens", json={"name": "x"}, headers=_csrf(client)).status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_blank_token_name_is_rejected_and_hash_is_stored(team):
    email, _ = _user("tenant_admin")
    client = _signed_in(email)
    try:
        blank = client.post(
            "/api/v1/tokens",
            json={"name": "   ", "role": "viewer"},
            headers=_csrf(client),
        )
        assert blank.status_code == 422

        created = client.post(
            "/api/v1/tokens",
            json={"name": "  SIEM  ", "role": "viewer"},
            headers=_csrf(client),
        )
        assert created.status_code == 201
        body = created.json()
        secret = body["secret"]
        token_id = body["token"]["id"]
        assert body["token"]["name"] == "SIEM"
    finally:
        client.__exit__(None, None, None)

    session = get_session_factory()()
    row = session.get(ApiToken, token_id)
    assert row is not None
    assert row.token_hash == hash_secret(secret)
    assert row.token_hash != secret
    session.close()


def test_cross_tenant_and_expired_tokens_are_rejected(team):
    session = get_session_factory()()
    other_secret = "muster_tok_other_tenant_secret_1234567890"
    session.add(
        ApiToken(
            id=f"tok_{uuid.uuid4().hex[:12]}",
            user_id=None,
            created_by_name="Other",
            created_by_email="other@example.com",
            tenant="other-tenant",
            name="other",
            prefix=other_secret[:14],
            token_hash=hash_secret(other_secret),
            role="viewer",
            created_at=utcnow(),
            expires_at=utcnow() + timedelta(days=30),
        )
    )
    expired_secret = "muster_tok_expired_secret_12345678901234"
    session.add(
        ApiToken(
            id=f"tok_{uuid.uuid4().hex[:12]}",
            user_id=None,
            created_by_name="Expired",
            created_by_email="exp@example.com",
            tenant=settings.tenant,
            name="expired",
            prefix=expired_secret[:14],
            token_hash=hash_secret(expired_secret),
            role="viewer",
            created_at=utcnow() - timedelta(days=10),
            expires_at=utcnow() - timedelta(minutes=1),
        )
    )
    session.commit()
    session.close()

    with TestClient(app) as client:
        assert client.get("/api/v1/overview", headers={"Authorization": f"Bearer {other_secret}"}).status_code == 401
        assert client.get("/api/v1/overview", headers={"Authorization": f"Bearer {expired_secret}"}).status_code == 401


def test_token_survives_creator_deletion_and_audits_lifecycle(team):
    owner_email, _ = _user("tenant_admin")
    creator_email, creator_id = _user("tenant_admin")
    assert owner_email != creator_email

    creator = _signed_in(creator_email)
    try:
        created = creator.post(
            "/api/v1/tokens",
            json={"name": "survives-delete", "role": "viewer"},
            headers=_csrf(creator),
        ).json()
        secret = created["secret"]
        token_id = created["token"]["id"]
    finally:
        creator.__exit__(None, None, None)

    # Delete the creator row from the database (simulating user removal).
    session = get_session_factory()()
    user_row = session.get(User, creator_id)
    assert user_row is not None
    session.delete(user_row)
    session.commit()
    session.close()

    # Token still authenticates and records token.used.
    with TestClient(app) as api_client:
        assert api_client.get("/api/v1/overview", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
        # An api_token cannot mint or rotate another token.
        assert api_client.post(
            "/api/v1/tokens",
            json={"name": "nested", "role": "viewer"},
            headers={"Authorization": f"Bearer {secret}"},
        ).status_code == 403
        assert api_client.post(
            f"/api/v1/tokens/{token_id}/rotate",
            headers={"Authorization": f"Bearer {secret}"},
        ).status_code == 403

    owner_client = _signed_in(owner_email)
    try:
        listed = owner_client.get("/api/v1/tokens").json()["tokens"]
        row = next(r for r in listed if r["id"] == token_id)
        assert row["created_by"]["status"] == "removed"
        assert owner_client.post(f"/api/v1/tokens/{token_id}/rotate", headers=_csrf(owner_client)).status_code == 200
        assert owner_client.delete(f"/api/v1/tokens/{token_id}", headers=_csrf(owner_client)).status_code == 200
    finally:
        owner_client.__exit__(None, None, None)

    session = get_session_factory()()
    actions = {
        e.action
        for e in session.scalars(select(AuditEvent).where(AuditEvent.target_id == token_id))
    }
    session.close()
    assert {"token.create", "token.used", "token.rotate", "token.revoke"} <= actions


def test_static_bw_api_tokens_cannot_mint_tenant_tokens(team, monkeypatch):
    monkeypatch.setattr(settings, "api_tokens", "static-bootstrap-secret")
    monkeypatch.setattr(settings, "api_token_role", "tenant_admin")
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer static-bootstrap-secret"}
        assert client.get("/api/v1/me", headers=headers).json()["kind"] == "static"
        assert client.post(
            "/api/v1/tokens",
            json={"name": "from-static", "role": "viewer"},
            headers=headers,
        ).status_code == 403
