"""The real-tenant validation harness, against mocked vendor responses."""

from __future__ import annotations

import json

import httpx

from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.validate import to_markdown, validate_plugin

MEMBERS = [
    {"id": "U1", "name": "ann", "deleted": False, "is_bot": False, "tz": "Europe/Paris", "is_admin": True,
     "profile": {"email": "ann@acme.test", "real_name": "Ann Lee", "title": "SRE"}},
    {"id": "U2", "name": "bo", "deleted": True, "is_bot": False, "profile": {"email": "bo@acme.test"}},
    # A member without profile.email: users:read.email missing, or a vendor change.
    {"id": "U3", "name": "cy", "deleted": False, "is_bot": False, "profile": {"real_name": "Cy"}},
    {"id": "B1", "name": "bot", "deleted": False, "is_bot": True, "profile": {}},
]


def slack(members, groups_ok=True) -> SlackPlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "team": "Acme"}, headers={"x-oauth-scopes": "users:read"})
        if method == "usergroups.list":
            if not groups_ok:
                return httpx.Response(200, json={"ok": False, "error": "paid_only"})
            return httpx.Response(200, json={"ok": True, "usergroups": [
                {"id": "S1", "handle": "oncall", "users": ["U1"]}]})
        return httpx.Response(200, json={"ok": True, "members": members})

    return SlackPlugin(SlackConnector("xoxb-test", client=httpx.Client(transport=httpx.MockTransport(handler))))


def test_a_healthy_slack_tenant_passes_without_personal_data():
    healthy = [m for m in MEMBERS if m["id"] != "U3"]
    report = validate_plugin("slack", slack(healthy))
    assert report.state in ("ok", "warn"), [c.__dict__ for c in report.checks]
    checks = {c.name: c for c in report.checks}
    assert checks["fields · users.list members"].state == "ok"
    assert checks["observe · seat of an active account"].state == "ok"
    assert checks["observe exit · a deactivated account"].state == "ok"
    assert report.facts["accounts"] == {"active": 1, "deactivated": 1}
    text = to_markdown(report, "test") + json.dumps(report.facts)
    for secret in ("ann@acme.test", "bo@acme.test", "Ann Lee", "U1", "xoxb-test"):
        assert secret not in text


def test_a_missing_field_fails_the_contract():
    report = validate_plugin("slack", slack(MEMBERS, groups_ok=False))
    email = next(f for f in report.fields if f.field == "profile.email")
    assert email.required and (email.present, email.total) == (2, 3)  # bots are left out
    assert report.state == "fail"
    assert report.facts["groups_readable"] is False
    assert "**missing**" in to_markdown(report, "test")
