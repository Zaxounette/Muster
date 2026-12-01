"""Regression tests for #95 (DNS pinning in vendor_client) and #84 (docs/permissions.md)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from muster import outbound
from muster.config import settings
from muster.connectors import gcp, google_auth, http, okta, slack, workspace
from muster.connectors.plugin import ConfigAuditContext

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# #95: vendor_client uses PinnedBackend and refuses DNS rebinding
# ---------------------------------------------------------------------------


def test_vendor_client_pins_dns_and_refuses_rebound_private_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", False)
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))])

    client = http.vendor_client("okta", timeout=5)
    assert isinstance(client._transport, http.RetryTransport)
    assert isinstance(client._transport.inner, outbound.BoundedTransport)
    inner_http = client._transport.inner.inner
    assert isinstance(inner_http, httpx.HTTPTransport)
    assert isinstance(inner_http._pool._network_backend, outbound.PinnedBackend)

    with pytest.raises(httpx.ConnectError, match="private or internal"):
        client.get("https://rebind.okta.test/api/v1/users")


def test_okta_rebound_address_surfaces_as_config_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", False)
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("169.254.169.254", 0))])

    conn = okta.OktaConnector("https://rebind.okta.test", "tok")
    conn._people = []  # skip people() so config_issues exercises its guarded reads
    conn.config_issues(ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        scopes=frozenset(),
    ))
    unread = {u.what for u in conn.config_unread()}
    assert "group rules" in unread


# ---------------------------------------------------------------------------
# #84: docs/permissions.md exists, is linked, and matches code scopes
# ---------------------------------------------------------------------------


def test_docs_permissions_exists_linked_and_matches_connector_scopes() -> None:
    perms = ROOT / "docs/permissions.md"
    assert perms.is_file(), "docs/permissions.md must exist"
    text = perms.read_text(encoding="utf-8")

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/permissions.md" in readme

    required_strings = (
        *okta.OKTA_SCOPES,
        *google_auth.WORKSPACE_SCOPES,
        *google_auth.GCP_SCOPES,
        workspace.REPORTS_SCOPE,
        workspace.LOGGING_SCOPE,
        workspace.SECURITY_SCOPE,
        workspace.GROUP_SETTINGS_SCOPE,
        gcp.CLOUD_PLATFORM_SCOPE,
        *slack.SlackConnector.REQUIRED_SCOPES,
        *slack.SlackConnector.OPTIONAL_SCOPES,
        "roles/iam.securityReviewer",
        "roles/logging.viewer",
        "roles/serviceusage.apiKeysViewer",
        "Organization Administrator",
        "Super Administrator",
    )
    for item in required_strings:
        assert item in text, f"docs/permissions.md missing {item!r}"
