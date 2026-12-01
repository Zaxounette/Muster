from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace.client import (
    CALENDAR_READONLY_SCOPE,
    GMAIL_READONLY_SCOPE,
    WorkspaceConnector,
)
from muster.connectors.workspace.plugin import PLUGIN
from muster.finding_types import get as get_type


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_221_gmail_forwarding_leaver_flags_suspended_and_deactivated_skips_active() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "active@acme.test", "suspended": False, "archived": False},
                {"primaryEmail": "leaver@acme.test", "suspended": False, "archived": False},
                {"primaryEmail": "susp@acme.test", "suspended": True, "archived": False},
            ]})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": []})
        if "/settings/delegates" in path:
            return httpx.Response(200, json={"delegates": []})
        if path.endswith("/leaver@acme.test/settings/autoForwarding"):
            return httpx.Response(200, json={
                "enabled": True,
                "emailAddress": "leaver.personal@gmail.test",
                "disposition": "leaveInInbox",
            })
        if path.endswith("/leaver@acme.test/settings/forwardingAddresses"):
            return httpx.Response(200, json={"forwardingAddresses": [
                {"forwardingEmail": "leaver.personal@gmail.test", "verificationStatus": "accepted"},
            ]})
        if path.endswith("/susp@acme.test/settings/autoForwarding"):
            return httpx.Response(200, json={"enabled": False})
        if path.endswith("/susp@acme.test/settings/forwardingAddresses"):
            return httpx.Response(200, json={"forwardingAddresses": []})
        raise AssertionError(path)

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        gmail_token_factory=lambda _user: (lambda: "gmail-tok"),
    )
    issues = [i for i in ws.config_issues(_ctx("active@acme.test")) if i.code == "gmail_forwarding_leaver"]
    assert len(issues) == 1
    assert issues[0].subject == "leaver@acme.test -> leaver.personal@gmail.test"
    assert "auto-forwarding enabled" in (issues[0].item or "")
    raw = json.loads(issues[0].raw or "{}")
    assert raw["auto_forwarding"]["emailAddress"] == "leaver.personal@gmail.test"
    assert raw["forwarding_addresses"][0]["forwardingEmail"] == "leaver.personal@gmail.test"
    assert get_type("gmail_forwarding_leaver").short == "Leaver mailbox auto-forwarding"


def test_221_gmail_forwarding_coverage_gap_recorded_when_scope_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "leaver@acme.test", "suspended": True},
            ]})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": []})
        if "/settings/delegates" in path:
            return httpx.Response(200, json={"delegates": []})
        if "/settings/autoForwarding" in path:
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        gmail_token_factory=lambda _user: (lambda: "gmail-tok"),
    )
    assert ws.config_issues(_ctx()) == []
    unread = ws.config_unread()
    assert len(unread) == 1
    assert unread[0].codes == ("gmail_forwarding_leaver",)
    assert GMAIL_READONLY_SCOPE in unread[0].reason


def test_221_calendar_delegate_risk_direct_group_reader_ignored_and_self_ignored() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "exec@acme.test", "suspended": False},
                {"primaryEmail": "assistant@acme.test", "suspended": False},
                {"primaryEmail": "ex-ea@acme.test", "suspended": True},
                {"primaryEmail": "reader@acme.test", "suspended": True},
            ]})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [{"email": "ea-pool@acme.test"}]})
        if path.endswith("/groups/ea-pool@acme.test/members"):
            return httpx.Response(200, json={"members": [
                {"email": "assistant@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "ex-ea@acme.test", "type": "USER", "role": "MEMBER"},
            ]})
        if path == "/calendar/v3/calendars/primary/acl":
            tok = request.headers.get("Authorization", "")
            if tok == "Bearer cal-exec@acme.test":
                return httpx.Response(200, json={"items": [
                    {"scope": {"type": "user", "value": "exec@acme.test"}, "role": "owner"},
                    {"scope": {"type": "user", "value": "assistant@acme.test"}, "role": "writer"},
                    {"scope": {"type": "user", "value": "reader@acme.test"}, "role": "reader"},
                    {"scope": {"type": "group", "value": "ea-pool@acme.test"}, "role": "writer"},
                    {"scope": {"type": "user", "value": "deleted@acme.test"}, "role": "owner"},
                ]})
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        calendar_token_factory=lambda user: (lambda u=user: f"cal-{u}"),
    )
    issues = [i for i in ws.config_issues(_ctx("exec@acme.test", "assistant@acme.test")) if i.code == "calendar_delegate_risk"]
    assert [i.subject for i in issues] == [
        "ex-ea@acme.test -> exec@acme.test",
        "deleted@acme.test -> exec@acme.test",
    ]
    assert get_type("calendar_delegate_risk").severity == "high"
    assert "ea-pool@acme.test" in (issues[0].item or "")
    assert "owner ACL" in (issues[1].item or "")
    assert get_type("calendar_delegate_risk").short == "Failing calendar delegate"


def test_221_calendar_delegate_coverage_gap_and_plugin_setting() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "exec@acme.test"}]})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": []})
        if path == "/calendar/v3/calendars/primary/acl":
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        calendar_token_factory=lambda _user: (lambda: "cal-tok"),
    )
    assert ws.config_issues(_ctx("exec@acme.test")) == []
    unread = ws.config_unread()
    assert len(unread) == 1
    assert unread[0].codes == ("calendar_delegate_risk",)
    assert CALENDAR_READONLY_SCOPE in unread[0].reason
    assert PLUGIN.settings_defaults["google_calendar_delegation"] is True
    assert "google_calendar_delegation" not in PLUGIN.optional_settings
    assert "google_calendar_delegation" in PLUGIN.settings_defaults


def test_221_demo_data_world_emits_gmail_forwarding_and_calendar_delegate_issues() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    codes = {i.code for i in issues}
    assert {"gmail_forwarding_leaver", "calendar_delegate_risk"} <= codes
