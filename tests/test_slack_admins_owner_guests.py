from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.finding_types import get as get_type


def _ctx(*active_emails: str, usergroups: tuple[str, ...] = ()) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(usergroups),
        grants=frozenset(("slack", "usergroup", g) for g in usergroups),
        active_emails=frozenset(active_emails),
    )


def test_257_slack_inactive_admin_and_unmanaged_primary_owner() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users.list"):
            return httpx.Response(200, json={
                "ok": True,
                "members": [
                    {
                        "id": "U-ACTIVE-ADMIN",
                        "name": "alice",
                        "deleted": False,
                        "is_admin": True,
                        "profile": {"email": "alice@acme.test"},
                    },
                    {
                        "id": "U-LEFT-ADMIN",
                        "name": "bob",
                        "deleted": True,
                        "is_admin": True,
                        "is_owner": True,
                        "profile": {"email": "bob@acme.test"},
                    },
                    {
                        "id": "U-PRIMARY",
                        "name": "founder",
                        "deleted": False,
                        "is_primary_owner": True,
                        "is_owner": True,
                        "is_admin": True,
                        "profile": {"email": "founder@acme.test"},
                    },
                ],
            })
        raise AssertionError(request.url.path)

    plugin = SlackPlugin(SlackConnector("xoxb-bot", client=httpx.Client(transport=httpx.MockTransport(handler))))
    issues = plugin.config_issues(_ctx("alice@acme.test"))
    got = sorted((i.code, i.subject, i.severity) for i in issues)
    assert got == sorted([
        ("slack_inactive_admin_role", "bob@acme.test", "high"),
        ("slack_primary_owner_unmanaged", "founder@acme.test", "high"),
    ])
    raw_bob = json.loads(next(i.raw for i in issues if i.code == "slack_inactive_admin_role") or "{}")
    assert raw_bob["is_owner"] is True
    assert get_type("slack_inactive_admin_role").short == "Inactive Slack admin flag"
    assert get_type("slack_primary_owner_unmanaged").short == "Unmanaged Slack primary owner"


def test_257_slack_guest_in_usergroup_flags_active_guest_ignores_internal_and_deleted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users.list"):
            return httpx.Response(200, json={
                "ok": True,
                "members": [
                    {"id": "U-ENG", "name": "alice", "deleted": False, "profile": {"email": "alice@acme.test"}},
                    {
                        "id": "U-GUEST",
                        "name": "guest",
                        "deleted": False,
                        "is_restricted": True,
                        "profile": {"email": "guest@partner.test", "guest_expiration_ts": 9999999999},
                    },
                    {
                        "id": "U-DEL-GUEST",
                        "name": "delguest",
                        "deleted": True,
                        "is_ultra_restricted": True,
                        "profile": {"email": "del@partner.test"},
                    },
                ],
            })
        if path.endswith("/usergroups.list"):
            return httpx.Response(200, json={
                "ok": True,
                "usergroups": [
                    {"id": "S-1", "handle": "eng-oncall", "name": "Eng OnCall", "users": ["U-ENG", "U-GUEST", "U-DEL-GUEST"]},
                ],
            })
        raise AssertionError(path)

    plugin = SlackPlugin(SlackConnector("xoxb-bot", client=httpx.Client(transport=httpx.MockTransport(handler))))
    issues = [i for i in plugin.config_issues(_ctx("alice@acme.test", usergroups=("eng-oncall",))) if i.code == "slack_guest_in_usergroup"]
    assert len(issues) == 1
    assert issues[0].subject == "guest@partner.test in @eng-oncall"
    assert issues[0].severity == "high"
    raw = json.loads(issues[0].raw or "{}")
    assert raw["usergroup"]["id"] == "S-1"
    assert raw["guest"]["id"] == "U-GUEST"
    assert get_type("slack_guest_in_usergroup").short == "Guest in baseline user group"


def test_257_demo_data_world_emits_slack_admin_owner_and_guest_usergroup_issues() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    codes = {i.code for i in issues}
    assert {
        "slack_inactive_admin_role",
        "slack_primary_owner_unmanaged",
        "slack_guest_in_usergroup",
    } <= codes
