"""Fixes found by the first run against a live Google tenant (v0.79.1)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from muster.connectors import gcp
from muster.connectors.plugin import ConnectorError, TestReadContext, _check_settings, builtin_plugins
from muster.connectors.workspace import WorkspaceConnector


def test_effective_access_gets_a_token_with_the_full_cloud_platform_scope(monkeypatch):
    """Role reads and Policy Troubleshooter refuse cloud-platform.read-only."""
    asked: list = []
    monkeypatch.setattr(gcp, "google_token", lambda settings, scopes=None: asked.append(scopes) or (lambda: "t"))
    settings = SimpleNamespace(gcp_effective_access=True, google_organization="")
    plugin = gcp._build(settings, {gcp.GROUP_DIRECTORY: object()})
    assert asked == [gcp.GCP_SCOPES, [gcp.CLOUD_PLATFORM_SCOPE]]
    assert plugin._effective is not None
    asked.clear()
    off = gcp._build(SimpleNamespace(gcp_effective_access=False, google_organization=""), {gcp.GROUP_DIRECTORY: object()})
    assert asked == [gcp.GCP_SCOPES] and off._effective is None
    assert off._federation is not None


def test_the_workspace_domain_is_required():
    spec = builtin_plugins()["workspace"]
    with pytest.raises(ConnectorError, match="MUSTER_GOOGLE_WORKSPACE_DOMAIN"):
        _check_settings(spec, SimpleNamespace(google_service_account_file="k.json", google_workspace_domain=""))
    _check_settings(spec, SimpleNamespace(google_service_account_file="k.json", google_workspace_domain="acme.test"))


def test_a_group_that_google_does_not_have_fails_the_test_read():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/members"):
            return httpx.Response(404, json={"error": {"code": 404, "message": "Resource Not Found: groupKey"}})
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={"users": []})
        return httpx.Response(200, json={})
    connector = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    checks = {c.capability: c for c in connector.test_read(TestReadContext(groups=("eng-platform",))).checks}
    assert checks["membership"].state == "error" and "404" in checks["membership"].detail
    assert checks["group_expansion"].state == "error"


def test_a_setting_named_file_keeps_its_path(monkeypatch, tmp_path):
    """MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE is the setting itself, not a file-variant of another one."""
    from muster.config import Settings
    from muster.connectors.plugin import plugin_setting
    key = tmp_path / "sa.json"
    key.write_text('{"client_email": "sa@p"}', encoding="utf-8")
    monkeypatch.setenv("MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE", str(key))
    monkeypatch.setenv("MUSTER_OKTA_PRIVATE_KEY_FILE", str(key))
    settings = Settings()
    assert plugin_setting(settings, "google_service_account_file") == str(key)
    # A _FILE variant still reads the file into the setting it names.
    assert plugin_setting(settings, "okta_private_key") == '{"client_email": "sa@p"}'
