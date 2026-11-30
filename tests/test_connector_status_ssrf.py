"""Regression tests for #112 (connector_store Q2 ref+dry_run bypass) and #114 (status.py redirect SSRF)."""

from __future__ import annotations

import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from muster import outbound, status
from muster.config import settings
from muster.db import get_session_factory
from muster.main import app
from muster.models import AuditEvent, VendorStatus
from muster.status import StatusSource


def test_q2_url_change_rejects_server_side_ref_even_with_dry_run(monkeypatch):
    """#112: supplying a server-side ref instead of plaintext value must not bypass the Q2 URL-change guard."""
    monkeypatch.setattr(settings, "allow_open_api", True)
    monkeypatch.setitem(settings.__pydantic_extra__, "okta_org_url", "https://acme.okta.com")
    monkeypatch.setitem(settings.__pydantic_extra__, "okta_token", "live-secret-token")

    called = False

    def fake_run_test(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"status": "ok", "checks": []}

    monkeypatch.setattr("muster.inventory.run_test", fake_run_test)

    with TestClient(app) as client:
        resp = client.put(
            "/api/v1/connectors/okta/config",
            json={
                "enabled": True,
                "dry_run": True,
                "values": {"okta_org_url": "https://evil.example.com"},
                "secrets": {"okta_token": {"ref": "env:MUSTER_OKTA_TOKEN"}},
            },
        )
    assert resp.status_code == 422
    assert "enter the credential again" in str(resp.json()["detail"])
    assert called is False


def test_q2_url_change_blocks_empty_before_url_when_env_secret_exists(monkeypatch):
    """#112: if env secret already exists and before URL was empty, setting a new URL still requires re-entering secret."""
    monkeypatch.setattr(settings, "allow_open_api", True)
    monkeypatch.setitem(settings.__pydantic_extra__, "okta_org_url", "")
    monkeypatch.setitem(settings.__pydantic_extra__, "okta_token", "live-secret-token")

    with TestClient(app) as client:
        resp = client.put(
            "/api/v1/connectors/okta/config",
            json={
                "enabled": True,
                "dry_run": True,
                "values": {"okta_org_url": "https://evil.example.com"},
                "secrets": {},
            },
        )
    assert resp.status_code == 422
    assert "enter the credential again" in str(resp.json()["detail"])


def test_connector_url_requires_https_in_production(monkeypatch):
    """#112: connector *_url settings must require https:// when not in dev/private-allowed mode."""
    monkeypatch.setattr(settings, "allow_open_api", True)
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "allow_private_destinations", False)
    monkeypatch.setattr(outbound, "_addresses", lambda host: [outbound.ipaddress.ip_address("93.184.216.34")])

    with TestClient(app) as client:
        resp = client.put(
            "/api/v1/connectors/okta/config",
            json={
                "enabled": True,
                "dry_run": True,
                "values": {"okta_org_url": "http://acme.okta.com"},
                "secrets": {"okta_token": {"value": "tok"}},
            },
        )
    assert resp.status_code == 422
    assert "https://" in str(resp.json()["detail"])


def test_dry_run_records_audit_event(monkeypatch):
    """#112: dry_run=True that runs run_test() must write a connector.config.test audit event."""
    monkeypatch.setattr(settings, "allow_open_api", True)
    monkeypatch.setattr("muster.inventory.run_test", lambda *_a, **_kw: {"status": "ok", "checks": []})

    session = get_session_factory()()
    try:
        before = session.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == "connector.config.test", AuditEvent.target_id == "demo_data")
        ) or 0
    finally:
        session.close()

    with TestClient(app) as client:
        resp = client.put(
            "/api/v1/connectors/demo_data/config",
            json={"enabled": True, "dry_run": True, "values": {}, "secrets": {}},
        )
    assert resp.status_code == 200, resp.json()

    session = get_session_factory()()
    try:
        after = session.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == "connector.config.test", AuditEvent.target_id == "demo_data")
        ) or 0
        assert after == before + 1
    finally:
        session.close()


def test_status_poller_blocks_redirect_to_private_ip(monkeypatch):
    """#114: status poller must use outbound.client (PinnedBackend) so 3xx redirects to private IPs are blocked."""
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "allow_private_destinations", False)

    def fake_addresses(host: str):
        if host == "status.example.com":
            return [outbound.ipaddress.ip_address("93.184.216.34")]
        if host == "internal.local":
            return [outbound.ipaddress.ip_address("169.254.169.254")]
        return []

    monkeypatch.setattr(outbound, "_addresses", fake_addresses)

    class FakeInnerBackend(httpcore.NetworkBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            raise AssertionError(f"unexpected direct connect to {host}:{port}")

        def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise httpcore.ConnectError("no unix")

        def sleep(self, seconds):
            pass

    backend = outbound.PinnedBackend(inner=FakeInnerBackend())
    with pytest.raises(httpcore.ConnectError, match="private or internal"):
        backend.connect_tcp("internal.local", 80)

    # Also verify status.poll_all uses outbound.client rather than unpinned bounded_http.get.
    used_outbound_client = False

    def fake_outbound_client(**kwargs):
        nonlocal used_outbound_client
        used_outbound_client = True

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "status.example.com":
                return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
            raise httpx.ConnectError("blocked private redirect")

        return httpx.Client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(outbound, "client", fake_outbound_client)

    session = get_session_factory()()
    try:
        src = StatusSource(app="okta", format="statuspage", url="https://status.example.com/summary.json")
        rows = status.collect_status(session, [src], apps={"okta"})
        assert used_outbound_client is True
        assert rows[0].error is not None
    finally:
        existing = session.get(VendorStatus, "okta")
        if existing is not None:
            session.delete(existing)
            session.commit()
        session.close()
