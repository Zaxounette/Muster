"""Regression tests for security hardening, CodeQL alerts, auth/RBAC, SSRF, and DoS fixes."""

from __future__ import annotations

import io
import logging
import socket
import time
import uuid
import zlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from muster import auth as auth_module
from muster import auth_throttle, connector_store, outbound
from muster import main as main_module
from muster import security as security_module
from muster.auth import create_local_user, reset_login_throttle
from muster.bounded_http import ResponseTooLarge, read_bounded
from muster.config import settings
from muster.connectors.plugin import MappingSpec, PluginSpec
from muster.db import get_session_factory
from muster.inventory import run_test
from muster.main import _RedactingFilter, app, create_app
from muster.models import AuditEvent, AuthSession, LoginFailure, utcnow
from muster.redaction import redact
from muster.security import hash_secret, load_session

PASSWORD = "correct horse battery staple"


@pytest.fixture()
def team(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_mode", "team")
    monkeypatch.setattr(settings, "api_tokens", "")
    reset_login_throttle()


def _make_user(role: str, *, disabled: bool = False, tenant: str | None = None) -> tuple[str, str]:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    db = get_session_factory()()
    try:
        user = create_local_user(db, email=email, password=PASSWORD, role=role)
        user.disabled = disabled
        if tenant is not None:
            user.tenant = tenant
        db.commit()
        return email, user.id
    finally:
        db.close()


def _sign_in(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, Any]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _csrf_headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get(settings.csrf_cookie_name) or ""}


# ---------------------------------------------------------------------------
# 1. Secret/error redaction & CodeQL #4, #6, #7, #8, #11
# ---------------------------------------------------------------------------


def test_redact_covers_dicts_yaml_headers_and_fernet() -> None:
    fernet_token = Fernet(Fernet.generate_key()).encrypt(b"top-secret").decode()
    samples = [
        ("{'access_token': 'pydict_secret_999', 'ok': True}", "pydict_secret_999"),
        ("client_secret: yaml_secret_value_123\nother: ok", "yaml_secret_value_123"),
        ("Cookie: muster_session=sess_secret_abc; muster_csrf=csrf_xyz", "sess_secret_abc"),
        ("X-Api-Key: xapikey_secret_456", "xapikey_secret_456"),
        (f"stored={fernet_token}", fernet_token),
    ]
    for text, secret in samples:
        out = redact(text)
        assert secret not in out, f"{secret!r} leaked in {out!r}"
        assert "[redacted]" in out


def test_redacting_filter_redacts_exc_info_and_non_str_args() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(_RedactingFilter())
    logger = logging.getLogger("test.hardening.filter")
    logger.handlers = [handler]
    logger.propagate = False

    # Non-str args (dict, Exception) are redacted while numeric %d / %.2f still format.
    logger.warning("payload=%s count=%d took=%.2fs", {"access_token": "dictSecret123"}, 3, 1.25)
    try:
        raise RuntimeError("boom Bearer excSecretToken999")
    except RuntimeError:
        logger.exception("failed with %s", RuntimeError("argSecretBearer Bearer argSecretToken888"))

    output = stream.getvalue()
    assert "dictSecret123" not in output
    assert "excSecretToken999" not in output
    assert "argSecretToken888" not in output
    assert "count=3 took=1.25s" in output
    assert "[redacted]" in output


def test_file_ref_hardening_rejects_traversal_nul_and_anchors_relative(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_dir = tmp_path / "secrets"
    secret_dir.mkdir()
    secret_file = secret_dir / "api.key"
    secret_file.write_text("my-secret-value\n", encoding="utf-8")
    outside_file = tmp_path / "outside.key"
    outside_file.write_text("nope", encoding="utf-8")

    monkeypatch.setattr(settings, "secret_file_dir", str(secret_dir))

    # Relative path is anchored to MUSTER_SECRET_FILE_DIR.
    assert connector_store.resolve_ref("file:api.key") == "my-secret-value"

    # NUL byte, traversal, and base dir itself are rejected without echoing paths.
    for bad in ("file:api.key\x00.txt", "file:../outside.key", f"file:{outside_file}", f"file:{secret_dir}"):
        with pytest.raises(connector_store.SecretError) as exc:
            connector_store.check_ref(bad)
        assert str(outside_file) not in str(exc.value)

    # Missing file inside dir does not echo the resolved path.
    with pytest.raises(connector_store.SecretError) as missing:
        connector_store.resolve_ref("file:does_not_exist.key")
    assert str(secret_dir) not in str(missing.value)


def test_run_test_and_mapping_do_not_leak_raw_exceptions(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ExplodingConnector:
        def test_read(self, _ctx: Any) -> Any:
            raise RuntimeError("psycopg OperationalError secret_dsn_12345")

    spec = PluginSpec(
        id="exploding",
        label="Exploding",
        provides=(),
        factory=lambda _s, _c: ExplodingConnector(),
        mapping=MappingSpec(
            setting="exploding_map",
            title="Map",
            help="",
            choices=lambda _c, _t: (_ for _ in ()).throw(ValueError("internal_mapping_secret_987")),
        ),
    )

    # run_test hides raw exception class and message for unexpected errors.
    monkeypatch.setattr("muster.inventory.instance_for", lambda _pid, _eff: ExplodingConnector())
    result = run_test(spec, settings)
    assert result["status"] == "error"
    detail = result["checks"][0]["detail"]
    assert "RuntimeError" not in detail
    assert "secret_dsn_12345" not in detail

    # get_mapping hides raw exception class and message.
    monkeypatch.setattr("muster.connectors.plugin.discover_plugins", lambda: {"exploding": spec})
    resp = client.get("/api/v1/connectors/exploding/mapping")
    assert resp.status_code == 200
    err = resp.json()["error"] or ""
    assert "ValueError" not in err
    assert "internal_mapping_secret_987" not in err


# ---------------------------------------------------------------------------
# 2. Auth, session, throttling & RBAC
# ---------------------------------------------------------------------------


def test_disabled_user_runs_dummy_password_verify(
    team: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    email, _ = _make_user("viewer", disabled=True)
    calls: list[str] = []
    real_verify = auth_module.verify_password

    def spy_verify(password: str, encoded: str | None) -> bool:
        calls.append(encoded or "")
        return real_verify(password, encoded)

    monkeypatch.setattr(auth_module, "verify_password", spy_verify)
    with TestClient(app) as client:
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 401
    assert len(calls) == 1
    assert calls[0] == auth_module._dummy_hash()


def test_successful_login_clears_account_throttle_key(team: None) -> None:
    email, _ = _make_user("viewer")
    account_key = f"{email}|*"
    db = get_session_factory()()
    try:
        for _ in range(3):
            auth_throttle._note_failure(account_key, db=db)
        before = db.scalars(
            select(LoginFailure).where(LoginFailure.key_hash == auth_throttle._key_hash(account_key))
        ).all()
        assert len(before) == 3
    finally:
        db.close()

    with TestClient(app) as client:
        _sign_in(client, email)

    db = get_session_factory()()
    try:
        after = db.scalars(
            select(LoginFailure).where(LoginFailure.key_hash == auth_throttle._key_hash(account_key))
        ).all()
        assert after == []
    finally:
        db.close()


def test_load_session_enforces_tenant_isolation() -> None:
    other_tenant = str(uuid.uuid4())
    _, user_id = _make_user("viewer", tenant=other_tenant)
    raw = "cross-tenant-session-" + uuid.uuid4().hex
    now = utcnow()
    db = get_session_factory()()
    try:
        db.add(
            AuthSession(
                id="ses_" + uuid.uuid4().hex[:12],
                user_id=user_id,
                token_hash=hash_secret(raw),
                csrf_hash=hash_secret("csrf"),
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        db.commit()
        assert load_session(db, raw) is None
    finally:
        db.close()


def test_invalid_session_cookie_in_legacy_mode_does_not_fallback_to_anonymous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_mode", "legacy")
    monkeypatch.setattr(settings, "api_tokens", "")
    with TestClient(app) as client:
        # No cookie: legacy open API still works.
        assert client.get("/api/v1/overview").status_code == 200
        # Invalid/expired session cookie: rejected with 401 instead of anonymous (*).
        client.cookies.set(settings.session_cookie_name, "bogus-expired-session-token")
        assert client.get("/api/v1/overview").status_code == 401


def test_revoke_token_blocks_api_tokens_and_static_tokens(team: None) -> None:
    admin_email, _ = _make_user("tenant_admin")
    with TestClient(app) as admin_client:
        _sign_in(admin_client, admin_email)
        created = admin_client.post(
            "/api/v1/tokens",
            json={"name": "admin-tok", "role": "tenant_admin"},
            headers=_csrf_headers(admin_client),
        ).json()
        tok_id = created["token"]["id"]
        tok_secret = created["secret"]

        target = admin_client.post(
            "/api/v1/tokens",
            json={"name": "target-tok", "role": "viewer"},
            headers=_csrf_headers(admin_client),
        ).json()
        target_id = target["token"]["id"]

    with TestClient(app) as api_client:
        # Even a tenant_admin API token cannot revoke tokens (session-only).
        resp = api_client.delete(
            f"/api/v1/tokens/{target_id}",
            headers={"Authorization": f"Bearer {tok_secret}"},
        )
        assert resp.status_code == 403

    # Clean up with admin session.
    with TestClient(app) as admin_client:
        _sign_in(admin_client, admin_email)
        assert admin_client.delete(f"/api/v1/tokens/{tok_id}", headers=_csrf_headers(admin_client)).status_code == 200
        assert admin_client.delete(f"/api/v1/tokens/{target_id}", headers=_csrf_headers(admin_client)).status_code == 200


def test_auth_config_omits_unauthenticated_recon_fields(client: TestClient) -> None:
    body = client.get("/api/v1/auth/config").json()
    assert set(body) == {"auth_mode", "local_login", "setup_required", "static_tokens"}
    for hidden in ("version", "tenant", "users"):
        assert hidden not in body


def test_api_docs_disabled_outside_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "allow_open_api", True)
    prod_app = create_app()
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/redoc").status_code == 404
        assert prod_client.get("/openapi.json").status_code == 404
        assert "content-security-policy" in prod_client.get("/docs").headers


def test_touch_session_skips_redundant_writes_within_window() -> None:
    _, user_id = _make_user("viewer")
    now = utcnow()
    db = get_session_factory()()
    try:
        ses = AuthSession(
            id="ses_" + uuid.uuid4().hex[:12],
            user_id=user_id,
            token_hash=hash_secret("touch-" + uuid.uuid4().hex),
            csrf_hash=hash_secret("csrf"),
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=1),
        )
        db.add(ses)
        db.commit()
        security_module.touch_session(db, ses)
        assert ses.last_seen_at == now
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. SSRF, DoS & runtime fixes
# ---------------------------------------------------------------------------


def test_spec_preview_requires_spec_write(team: None) -> None:
    viewer_email, _ = _make_user("viewer")
    with TestClient(app) as client:
        _sign_in(client, viewer_email)
        resp = client.post(
            "/api/v1/spec/preview",
            json={"proposed": "tenant: acme\nbaselines: []"},
            headers=_csrf_headers(client),
        )
        assert resp.status_code == 403
        assert "spec:write" in resp.json()["detail"]


@pytest.mark.parametrize(
    "url",
    [
        "https://[2002:0a00:0001::1]/hook",  # 6to4 embedding 10.0.0.1
        "https://[2002:0808:0808::1]/hook",  # 6to4 (blocked unconditionally)
        "https://[2001:0000:4136:e378:8000:63bf:3fff:fdd2]/hook",  # Teredo
        "https://[64:ff9b:1::10.0.0.1]/hook",  # RFC 8215 local-use NAT64
    ],
)
def test_outbound_blocks_ipv6_transition_and_local_nat64(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "allow_private_destinations", False)
    with pytest.raises(outbound.DestinationError):
        outbound.check_destination(url)


def test_outbound_dns_resolution_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow_resolve(*_args: Any, **_kwargs: Any) -> list[Any]:
        time.sleep(1.0)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", slow_resolve)
    started = time.monotonic()
    addrs = outbound._addresses("slow.example.invalid", timeout=0.05)
    elapsed = time.monotonic() - started
    assert addrs == []
    assert elapsed < 0.5


def test_bounded_http_streams_deflate_both_zlib_and_raw() -> None:
    payload = b"hello muster deflate streaming! " * 100
    zlib_bytes = zlib.compress(payload)
    raw_compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    raw_bytes = raw_compressor.compress(payload) + raw_compressor.flush()

    # Chunk into tiny 7-byte slices to verify streaming across chunk boundaries.
    def slice_chunks(data: bytes) -> list[bytes]:
        return [data[i : i + 7] for i in range(0, len(data), 7)]

    assert read_bounded(slice_chunks(zlib_bytes), "deflate", len(payload) + 10) == payload
    assert read_bounded(slice_chunks(raw_bytes), "deflate", len(payload) + 10) == payload

    with pytest.raises(ResponseTooLarge):
        read_bounded(slice_chunks(zlib_bytes), "deflate", 32)
    with pytest.raises(ResponseTooLarge):
        read_bounded(slice_chunks(raw_bytes), "deflate", 32)


def test_audit_search_escapes_ilike_wildcards(team: None) -> None:
    auditor_email, _ = _make_user("auditor")
    db = get_session_factory()()
    try:
        db.add(
            AuditEvent(
                id="aud_" + uuid.uuid4().hex[:12],
                tenant=settings.tenant,
                action="test.literal_percent%hit",
                actor_email="user_100%@example.com",
                created_at=utcnow(),
            )
        )
        db.add(
            AuditEvent(
                id="aud_" + uuid.uuid4().hex[:12],
                tenant=settings.tenant,
                action="test.other.event",
                actor_email="other@example.com",
                created_at=utcnow(),
            )
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        _sign_in(client, auditor_email)
        # Searching for "%" should only match the literal "%" actor, not every row.
        resp = client.get("/api/v1/audit", params={"actor": "%"})
        assert resp.status_code == 200
        actors = [e["actor_email"] for e in resp.json()["events"]]
        assert "user_100%@example.com" in actors
        assert "other@example.com" not in actors


def test_head_revision_is_cached_and_main_lazy_app(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    real = main_module.head_revision

    def counting() -> str | None:
        nonlocal calls
        calls += 1
        return real()

    main_module._cached_head_revision.cache_clear()
    monkeypatch.setattr(main_module, "head_revision", counting)
    try:
        first = main_module._cached_head_revision()
        second = main_module._cached_head_revision()
        assert first == second
        assert calls == 1
    finally:
        main_module._cached_head_revision.cache_clear()
