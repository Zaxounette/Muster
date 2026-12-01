from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace.client import SECURITY_SCOPE, WorkspaceConnector
from muster.connectors.workspace.plugin import PLUGIN
from muster.finding_types import get as get_type


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_238_unapproved_wide_oauth_grant_flags_active_user_respects_allowlist_and_narrow_scopes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "alice@acme.test", "suspended": False, "archived": False},
                {"primaryEmail": "bob@acme.test", "suspended": False, "archived": False},
            ]})
        if path.endswith("/users/alice@acme.test/tokens"):
            return httpx.Response(200, json={"items": [
                {
                    "clientId": "rogue-app.apps.googleusercontent.com",
                    "displayText": "Rogue Mail Sync",
                    "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                },
                {
                    "clientId": "approved-backup.apps.googleusercontent.com",
                    "displayText": "Approved Backup",
                    "scopes": ["https://www.googleapis.com/auth/drive"],
                },
            ]})
        if path.endswith("/users/bob@acme.test/tokens"):
            return httpx.Response(200, json={"items": [
                {
                    "clientId": "calendar-viewer.apps.googleusercontent.com",
                    "displayText": "Calendar Viewer",
                    "scopes": ["https://www.googleapis.com/auth/calendar.readonly"],
                },
            ]})
        raise AssertionError(path)

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        security_token=lambda: "sec-tok",
        oauth_allowlist="approved-backup.apps.googleusercontent.com",
    )
    issues = [i for i in ws.config_issues(_ctx("alice@acme.test", "bob@acme.test")) if i.code == "unapproved_wide_oauth_grant"]
    assert len(issues) == 1
    assert issues[0].subject == "Rogue Mail Sync (alice@acme.test)"
    assert issues[0].severity == "high"
    assert "gmail.readonly" in (issues[0].item or "")
    raw = json.loads(issues[0].raw or "{}")
    assert raw["token"]["clientId"] == "rogue-app.apps.googleusercontent.com"
    assert get_type("unapproved_wide_oauth_grant").short == "Unapproved wide OAuth grant"


def test_238_coverage_gap_and_plugin_setting() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "alice@acme.test"}]})
        if path.endswith("/tokens"):
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        security_token=lambda: "sec-tok",
    )
    assert ws.config_issues(_ctx("alice@acme.test")) == []
    unread = ws.config_unread()
    assert len(unread) == 1
    assert "unapproved_wide_oauth_grant" in unread[0].codes
    assert SECURITY_SCOPE in unread[0].reason
    assert "google_oauth_allowlist" in PLUGIN.settings_defaults
    assert "google_oauth_allowlist" not in PLUGIN.optional_settings
    assert "google_oauth_allowlist" in PLUGIN.settings_defaults


def test_238_demo_data_world_emits_unapproved_wide_oauth_grant() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    assert "unapproved_wide_oauth_grant" in {i.code for i in issues}
