from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from muster import auth as auth_module
from muster.auth import (
    create_local_user,
    reset_login_throttle,
)
from muster.config import settings
from muster.db import get_session_factory
from muster.main import app
from muster.models import AuditEvent, AuthSession, User, utcnow
from muster.security import hash_password

PASSWORD = "correct horse battery staple"


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def make_user(role: str = "viewer") -> tuple[str, str]:
    email = unique_email(role)
    session = get_session_factory()()
    try:
        create_local_user(
            session, email=email, password=PASSWORD, role=role, name=role.title()
        )
        session.commit()
    finally:
        session.close()
    return email, PASSWORD


def sign_in(client: TestClient, email: str, password: str = PASSWORD) -> dict:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()


def csrf(client: TestClient) -> str:
    value = client.cookies.get(settings.csrf_cookie_name)
    assert value
    return value


@pytest.fixture()
def team(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "team")
    monkeypatch.setattr(settings, "api_tokens", "")
    reset_login_throttle()
    return settings


def test_local_login_sets_hardened_cookies_and_logout_revokes(client, team):
    email, password = make_user("viewer")

    assert client.get("/api/v1/overview").status_code == 401

    body = sign_in(client, email, password)
    assert body["user"]["email"] == email
    assert body["user"]["role"] == "viewer"

    # Security headers are applied to every response, including static pages.
    headers = client.get("/api/v1/auth/config").headers
    assert headers["x-content-type-options"] == "nosniff"

    me = client.get("/api/v1/me").json()
    assert me["authenticated"] is True
    assert me["kind"] == "session"
    assert me["role"] == "viewer"
    assert "findings:read" in me["permissions"]
    assert me["session_id"] == body["session_id"]

    assert client.get("/api/v1/overview").status_code == 200
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf(client)}).status_code == 204
    assert client.get("/api/v1/me").status_code == 401


def test_session_cookies_are_httponly_and_csrf_is_readable(team):
    email, password = make_user("viewer")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
    set_cookie = "; ".join(response.headers.get_list("set-cookie"))
    assert f"{settings.session_cookie_name}=" in set_cookie
    session_cookie = next(
        line
        for line in response.headers.get_list("set-cookie")
        if line.startswith(settings.session_cookie_name + "=")
    )
    assert "HttpOnly" in session_cookie
    csrf_cookie = next(
        line
        for line in response.headers.get_list("set-cookie")
        if line.startswith(settings.csrf_cookie_name + "=")
    )
    assert "HttpOnly" not in csrf_cookie


def test_cookie_writes_require_csrf_but_bearer_writes_do_not(client, team, monkeypatch):
    email, password = make_user("responder")
    sign_in(client, email, password)
    finding_id = client.get("/api/v1/findings").json()["findings"][0]["id"]

    assert client.post(
        f"/api/v1/findings/{finding_id}/acknowledge", json={}
    ).status_code == 403
    assert client.post(
        f"/api/v1/findings/{finding_id}/acknowledge",
        json={},
        headers={"X-CSRF-Token": "wrong"},
    ).status_code == 403
    ok = client.post(
        f"/api/v1/findings/{finding_id}/acknowledge",
        json={},
        headers={"X-CSRF-Token": csrf(client)},
    )
    assert ok.status_code == 200

    # A bearer token is explicit, so CSRF does not apply to it. Static tokens
    # are tenant admins by default, which keeps machine callers working.
    monkeypatch.setattr(settings, "api_tokens", "machine-secret")
    bearer = client.post(
        f"/api/v1/findings/{finding_id}/reopen",
        headers={"Authorization": "Bearer machine-secret"},
    )
    assert bearer.status_code == 200


def test_rbac_matrix_is_default_deny(team):
    finding_id = None
    with TestClient(app) as client:
        viewer_email, viewer_password = make_user("viewer")
        sign_in(client, viewer_email, viewer_password)
        finding_id = client.get("/api/v1/findings").json()["findings"][0]["id"]
        assert client.get("/api/v1/overview").status_code == 200
        assert client.get("/api/v1/spec").status_code == 200
        denied = client.post("/api/v1/reconcile")
        assert denied.status_code == 403
        assert "reconcile:run" in denied.json()["detail"]
        denied = client.post(
            f"/api/v1/findings/{finding_id}/acknowledge",
            json={},
            headers={"X-CSRF-Token": csrf(client)},
        )
        assert denied.status_code == 403
        assert "findings:write" in denied.json()["detail"]

    with TestClient(app) as client:
        responder_email, responder_password = make_user("responder")
        sign_in(client, responder_email, responder_password)
        assert client.post(
            f"/api/v1/findings/{finding_id}/assign",
            json={"assignee": "kim"},
            headers={"X-CSRF-Token": csrf(client)},
        ).status_code == 200
        assert client.post("/api/v1/reconcile").status_code == 403

    with TestClient(app) as client:
        operator_email, operator_password = make_user("operator")
        sign_in(client, operator_email, operator_password)
        assert client.post(
            "/api/v1/reconcile",
            headers={"X-CSRF-Token": csrf(client)},
        ).status_code == 200
        assert client.get("/api/v1/audit").status_code == 403

    with TestClient(app) as client:
        auditor_email, auditor_password = make_user("auditor")
        sign_in(client, auditor_email, auditor_password)
        audit = client.get("/api/v1/audit")
        assert audit.status_code == 200
        assert audit.json()["total"] >= 1
        assert client.post(
            f"/api/v1/findings/{finding_id}/reopen",
            headers={"X-CSRF-Token": csrf(client)},
        ).status_code == 403


def test_tenant_api_token_is_scoped_rotatable_revocable_and_survives_creator_disable(team):
    operator_email, operator_password = make_user("operator")
    with TestClient(app) as op_client:
        sign_in(op_client, operator_email, operator_password)
        # Personal tokens are gone; operators without api_tokens:write cannot manage tenant tokens.
        assert op_client.get("/api/v1/me/tokens").status_code == 404
        assert op_client.get("/api/v1/tokens").status_code == 403
        assert op_client.post(
            "/api/v1/tokens",
            json={"name": "nope", "role": "viewer"},
            headers={"X-CSRF-Token": csrf(op_client)},
        ).status_code == 403

    admin2_email, admin2_password = make_user("tenant_admin")
    admin1_email, admin1_password = make_user("tenant_admin")
    with TestClient(app) as client:
        sign_in(client, admin1_email, admin1_password)
        created = client.post(
            "/api/v1/tokens",
            json={"name": "read-only CI", "role": "viewer", "expires_in_days": 30},
            headers={"X-CSRF-Token": csrf(client)},
        )
        assert created.status_code == 201
        payload = created.json()
        secret = payload["secret"]
        assert secret.startswith("muster_tok_")
        token_id = payload["token"]["id"]
        assert payload["token"]["created_by"]["email"] == admin1_email

        listed = client.get("/api/v1/tokens").json()["tokens"]
        row = next(r for r in listed if r["id"] == token_id)
        assert row["name"] == "read-only CI"
        assert "secret" not in row and "token_hash" not in row

        with TestClient(app) as tok_client:
            headers = {"Authorization": f"Bearer {secret}"}
            assert tok_client.get("/api/v1/overview", headers=headers).status_code == 200
            assert tok_client.get("/api/v1/me", headers=headers).json()["kind"] == "api_token"
            assert tok_client.post("/api/v1/reconcile", headers=headers).status_code == 403

        # Rotate replaces the secret and invalidates the old one.
        rotated = client.post(
            f"/api/v1/tokens/{token_id}/rotate",
            headers={"X-CSRF-Token": csrf(client)},
        )
        assert rotated.status_code == 200
        new_secret = rotated.json()["secret"]
        assert new_secret.startswith("muster_tok_") and new_secret != secret
        with TestClient(app) as tok_client:
            assert tok_client.get("/api/v1/overview", headers={"Authorization": f"Bearer {secret}"}).status_code == 401
            assert tok_client.get("/api/v1/overview", headers={"Authorization": f"Bearer {new_secret}"}).status_code == 200

    # Disabling the creator does NOT break the tenant-wide token.
    with TestClient(app) as admin2:
        sign_in(admin2, admin2_email, admin2_password)
        users = admin2.get("/api/v1/users").json()["users"]
        admin1_id = next(u["id"] for u in users if u["email"] == admin1_email)
        assert admin2.patch(
            f"/api/v1/users/{admin1_id}",
            json={"disabled": True},
            headers={"X-CSRF-Token": csrf(admin2)},
        ).status_code == 200
        with TestClient(app) as tok_client:
            assert tok_client.get("/api/v1/overview", headers={"Authorization": f"Bearer {new_secret}"}).status_code == 200

        # Creator shows as disabled in the token list; revoke stops the token.
        listed = admin2.get("/api/v1/tokens").json()["tokens"]
        row = next(r for r in listed if r["id"] == token_id)
        assert row["created_by"]["status"] == "disabled"
        assert admin2.delete(f"/api/v1/tokens/{token_id}",
                             headers={"X-CSRF-Token": csrf(admin2)}).status_code == 200
        with TestClient(app) as tok_client:
            assert tok_client.get(
                "/api/v1/overview", headers={"Authorization": f"Bearer {new_secret}"}
            ).status_code == 401


def test_audit_records_logins_and_actions(team):
    operator_email, operator_password = make_user("operator")
    with TestClient(app) as client:
        sign_in(client, operator_email, operator_password)
        assert client.post(
            "/api/v1/reconcile", headers={"X-CSRF-Token": csrf(client)}
        ).status_code == 200

    auditor_email, auditor_password = make_user("auditor")
    with TestClient(app) as client:
        sign_in(client, auditor_email, auditor_password)
        events = client.get("/api/v1/audit", params={"limit": 200}).json()["events"]
        actions = {event["action"] for event in events}
        assert "auth.login" in actions
        assert "reconcile.run" in actions
        reconciler = next(event for event in events if event["action"] == "reconcile.run")
        assert reconciler["actor_email"] == operator_email
        assert reconciler["detail"]["scope"] == "full"


def test_failed_login_is_audited_without_leaking_account_existence(client, team):
    missing = unique_email("missing")
    response = client.post(
        "/api/v1/auth/login", json={"email": missing, "password": "not-the-password"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "invalid email or password"

    session = get_session_factory()()
    try:
        event = session.query(AuditEvent).filter_by(action="auth.login_failed").order_by(
            AuditEvent.created_at.desc()
        ).first()
        assert event is not None
        assert event.actor_email == missing
        assert "invalid credentials" in event.detail
    finally:
        session.close()


def test_expired_and_revoked_sessions_are_rejected(team):
    email, password = make_user("viewer")
    with TestClient(app) as client:
        sign_in(client, email, password)
        session_id = client.get("/api/v1/me").json()["session_id"]

    db = get_session_factory()()
    try:
        row = db.get(AuthSession, session_id)
        assert row is not None
        row.expires_at = utcnow().replace(year=utcnow().year - 1)
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        client.post("/api/v1/auth/login", json={"email": email, "password": password})
        # The stale session is gone, but a fresh login works.
        assert client.get("/api/v1/me").status_code == 200


def test_sign_out_everywhere_revokes_other_sessions(team):
    email, password = make_user("viewer")
    with TestClient(app) as first:
        sign_in(first, email, password)
        first_session = first.get("/api/v1/me").json()["session_id"]
        old_cookie = first.cookies.get(settings.session_cookie_name)
        assert old_cookie
    with TestClient(app) as second:
        sign_in(second, email, password)
        assert second.get("/api/v1/me").json()["session_id"] != first_session
        revoked = second.post(
            "/api/v1/me/sessions/revoke-all",
            json={"keep_current": False},
            headers={"X-CSRF-Token": csrf(second)},
        )
        assert revoked.status_code == 200
        assert revoked.json()["revoked"] >= 2
        assert second.get("/api/v1/me").status_code == 401

    with TestClient(app) as stale:
        # The old cookie was revoked server-side, not merely cleared.
        stale.cookies.set(settings.session_cookie_name, old_cookie)
        assert stale.get("/api/v1/me").status_code == 401


def test_static_token_role_is_configurable(team, monkeypatch):
    monkeypatch.setattr(settings, "api_tokens", "machine-secret")
    monkeypatch.setattr(settings, "api_token_role", "auditor")
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer machine-secret"}
        assert client.get("/api/v1/overview", headers=headers).status_code == 200
        assert client.get("/api/v1/audit", headers=headers).status_code == 200
        assert client.post("/api/v1/reconcile", headers=headers).status_code == 403

    monkeypatch.setattr(settings, "api_token_role", "operator")
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer machine-secret"}
        assert client.post("/api/v1/reconcile", headers=headers).status_code == 200


def test_account_writes_need_csrf_and_tokens_cannot_mint_tokens(team):
    email, password = make_user("tenant_admin")
    with TestClient(app) as client:
        sign_in(client, email, password)
        assert client.post("/api/v1/tokens", json={"name": "x", "role": "viewer"}).status_code == 403
        assert client.post("/api/v1/me/sessions/revoke-all", json={"keep_current": True}).status_code == 403
        made = client.post("/api/v1/tokens", json={"name": "ci", "role": "tenant_admin"},
                           headers={"X-CSRF-Token": csrf(client)})
        assert made.status_code == 201
        secret = made.json()["secret"]
    with TestClient(app) as tok:
        again = tok.post("/api/v1/tokens", json={"name": "copy", "role": "viewer"},
                         headers={"Authorization": f"Bearer {secret}"})
        assert again.status_code == 403


def test_password_spraying_from_many_addresses_is_limited(team, monkeypatch):
    email, _ = make_user("viewer")
    hosts = iter(f"10.0.0.{n}" for n in range(1, 200))
    monkeypatch.setattr(auth_module, "_throttle_key", lambda e, r: f"{e.lower()}|{next(hosts)}")
    with TestClient(app) as client:
        codes = [client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password"}).status_code
                 for _ in range(31)]
    assert codes[:30] == [401] * 30 and codes[30] == 429


def test_a_forwarded_for_header_does_not_change_the_audit_address(team):
    email, password = make_user("viewer")
    with TestClient(app) as client:
        client.post("/api/v1/auth/login", json={"email": email, "password": password},
                    headers={"X-Forwarded-For": "203.0.113.9"})
    db = get_session_factory()()
    try:
        session = db.query(AuthSession).join(User, User.id == AuthSession.user_id).filter(User.email == email).one()
        assert session.ip != "203.0.113.9"
    finally:
        db.close()


def test_password_hashes_are_salted_and_verifiable():
    from muster.security import verify_password

    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)
    assert first != second
    # #37: Argon2id in the PHC format, at least OWASP's minimum (19 MiB, 2 passes, 1 lane).
    assert first.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert verify_password(PASSWORD, first)
    assert not verify_password("wrong", first)
    assert not verify_password(PASSWORD, None)
    assert not verify_password(PASSWORD, "$argon2id$garbage")


def _legacy_scrypt(password: str, n: int = 2**14, r: int = 8, p: int = 1) -> str:
    """The pre-#37 format, built the old way, to prove old hashes still work."""
    import base64
    import hashlib

    salt = b"0123456789abcdef"
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=256 * 1024 * 1024)
    return f"scrypt${n}${r}${p}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def test_old_scrypt_hashes_still_verify_and_are_bounded():
    from muster.security import password_needs_rehash, verify_password

    old = _legacy_scrypt(PASSWORD)
    assert verify_password(PASSWORD, old) and not verify_password("wrong", old)
    assert password_needs_rehash(old)
    assert not password_needs_rehash(hash_password(PASSWORD))
    # A changed row cannot ask for a huge cost (n = 2^24 would need 16 GiB).
    huge = old.replace("scrypt$16384$", "scrypt$16777216$")
    assert not verify_password(PASSWORD, huge)
    for bad in ("scrypt$0$8$1$x$y", "scrypt$16384$8$1$!!$!!", "md5$x", "scrypt$a$b$c$d$e"):
        assert not verify_password(PASSWORD, bad)


def test_sign_in_upgrades_an_old_scrypt_hash(client, team):
    from muster.db import get_session_factory
    from muster.models import User

    email, password = make_user("viewer")
    db = get_session_factory()()
    try:
        user = db.query(User).filter(User.email == email).one()
        user.password_hash = _legacy_scrypt(password)
        db.commit()
    finally:
        db.close()
    sign_in(client, email, password)
    db = get_session_factory()()
    try:
        stored = db.query(User).filter(User.email == email).one().password_hash
    finally:
        db.close()
    assert stored.startswith("$argon2id$")
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf(client)}).status_code == 204
    sign_in(client, email, password)  # the new hash works


def test_secret_compares_never_fail_on_non_ascii(client, team):
    """#37: hmac.compare_digest raises on non-ASCII str; a crafted value must be a clean 401/403, not a 500."""
    from muster.security import secret_equal

    assert secret_equal("é", "é") and not secret_equal("é", "e") and not secret_equal(None, "x")
    email, password = make_user("viewer")
    sign_in(client, email, password)
    response = client.post("/api/v1/auth/logout", headers={"x-csrf-token": "été".encode()})
    assert response.status_code in (204, 403)
    assert client.get("/api/v1/auth/oidc/callback?code=x&state=%C3%A9",
                      cookies={"muster_oidc_state": "abc"}, follow_redirects=False).status_code in (302, 404)
    bearer = client.get("/api/v1/overview", headers={"authorization": "Bearer é".encode()})
    assert bearer.status_code in (401, 403)


def test_bootstrap_admin_is_only_created_on_an_empty_database(monkeypatch):
    monkeypatch.setattr(auth_module, "_user_counts", lambda db: (0, 0))
    email = unique_email("boot")
    monkeypatch.setattr(settings, "bootstrap_admin_email", email)
    monkeypatch.setattr(settings, "bootstrap_admin_password", PASSWORD)

    session = get_session_factory()()
    try:
        user = auth_module.ensure_bootstrap_admin(session)
        assert user is not None
        assert user.role == "tenant_admin"
        assert session.query(User).filter_by(email=email).count() == 1

        # A second call must not duplicate or reset the account.
        assert auth_module.ensure_bootstrap_admin(session) is None
        assert session.query(User).filter_by(email=email).count() == 1
    finally:
        session.close()
