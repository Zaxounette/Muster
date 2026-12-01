"""Tests for Workspace Gmail mailbox delegate IAM verification (#208)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace import GMAIL_READONLY_SCOPE, WorkspaceConnector, WorkspacePlugin


def _make_connector(
    *,
    users: list[dict[str, object]],
    groups: list[dict[str, object]],
    group_members: dict[str, list[dict[str, object]]],
    delegates_by_mailbox: dict[str, tuple[int, dict[str, object]]],
    gmail_enabled: bool = True,
) -> WorkspaceConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/admin/directory/v1/users"):
            return httpx.Response(200, json={"users": users})
        if path.endswith("/admin/directory/v1/groups"):
            return httpx.Response(200, json={"groups": groups})
        if "/admin/directory/v1/groups/" in path and path.endswith("/members"):
            group_email = path.split("/groups/")[1].split("/members")[0]
            return httpx.Response(200, json={"members": group_members.get(group_email, [])})
        if "/gmail/v1/users/" in path and path.endswith("/settings/delegates"):
            mailbox = path.split("/gmail/v1/users/")[1].split("/settings/delegates")[0]
            status, body = delegates_by_mailbox.get(mailbox, (200, {"delegates": []}))
            return httpx.Response(status, json=body)
        return httpx.Response(404, json={"error": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(
        token=lambda: "dir-token",
        domain="acme.test",
        client=client,
        gmail_token_factory=(lambda _email: (lambda: "gmail-token")) if gmail_enabled else None,
    )


def _ctx(*active: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        active_emails=frozenset(active),
    )


def test_clean_direct_and_group_delegation_pass():
    conn = _make_connector(
        users=[
            {"id": "1", "primaryEmail": "ceo@acme.test", "suspended": False, "archived": False},
            {"id": "2", "primaryEmail": "ea@acme.test", "suspended": False, "archived": False},
            {"id": "3", "primaryEmail": "alice@acme.test", "suspended": False, "archived": False},
        ],
        groups=[{"email": "support-delegates@acme.test", "name": "Support Delegates"}],
        group_members={
            "support-delegates@acme.test": [{"email": "alice@acme.test", "type": "USER", "role": "MEMBER"}],
        },
        delegates_by_mailbox={
            "ceo@acme.test": (200, {"delegates": [{"delegateEmail": "ea@acme.test", "verificationStatus": "accepted"}]}),
            "ea@acme.test": (200, {"delegates": [{"delegateEmail": "support-delegates@acme.test", "verificationStatus": "accepted"}]}),
        },
    )
    issues = conn.config_issues(_ctx("ceo@acme.test", "ea@acme.test", "alice@acme.test"))
    assert issues == []
    assert conn.config_unread() == []


def test_empty_delegation_passes():
    conn = _make_connector(
        users=[{"id": "1", "primaryEmail": "ceo@acme.test", "suspended": False, "archived": False}],
        groups=[],
        group_members={},
        delegates_by_mailbox={"ceo@acme.test": (200, {})},
    )
    assert conn.config_issues(_ctx("ceo@acme.test")) == []


def test_direct_delegate_leaver_suspended_and_unmanaged_fail():
    conn = _make_connector(
        users=[
            {"id": "1", "primaryEmail": "ceo@acme.test", "suspended": False, "archived": False},
            {"id": "2", "primaryEmail": "leaver@acme.test", "suspended": False, "archived": False},
            {"id": "3", "primaryEmail": "susp@acme.test", "suspended": True, "archived": False},
        ],
        groups=[],
        group_members={},
        delegates_by_mailbox={
            "ceo@acme.test": (200, {"delegates": [
                {"delegateEmail": "leaver@acme.test", "verificationStatus": "accepted"},
                {"delegateEmail": "susp@acme.test", "verificationStatus": "accepted"},
                {"delegateEmail": "deleted@acme.test", "verificationStatus": "accepted"},
            ]}),
        },
    )
    issues = [i for i in conn.config_issues(_ctx("ceo@acme.test")) if i.code == "gmail_delegate_risk"]
    assert len(issues) == 3
    by_subject = {i.subject: i for i in issues}
    assert "deactivated or unmanaged in IdP" in by_subject["leaver@acme.test -> ceo@acme.test"].item
    assert "Workspace account is suspended" in by_subject["susp@acme.test -> ceo@acme.test"].item
    assert "account missing or deleted in Workspace" in by_subject["deleted@acme.test -> ceo@acme.test"].item
    raw = json.loads(by_subject["leaver@acme.test -> ceo@acme.test"].raw or "{}")
    assert raw["path"] == "ceo@acme.test -> leaver@acme.test"
    assert raw["delegate"]["delegateEmail"] == "leaver@acme.test"
    assert "leaver@acme.test" in (raw["delegates_response"] or "")


def test_group_delegate_with_nested_group_expansion_records_path_and_raw():
    conn = _make_connector(
        users=[
            {"id": "1", "primaryEmail": "billing@acme.test", "suspended": False, "archived": False},
            {"id": "2", "primaryEmail": "active@acme.test", "suspended": False, "archived": False},
            {"id": "3", "primaryEmail": "ex@acme.test", "suspended": False, "archived": False},
            {"id": "4", "primaryEmail": "arch@acme.test", "suspended": False, "archived": True},
        ],
        groups=[
            {"email": "billing-delegates@acme.test", "name": "Billing Delegates"},
            {"email": "tier2-nested@acme.test", "name": "Tier2 Nested"},
        ],
        group_members={
            "billing-delegates@acme.test": [
                {"email": "active@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "tier2-nested@acme.test", "type": "GROUP", "role": "MEMBER"},
            ],
            "tier2-nested@acme.test": [
                {"email": "ex@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "arch@acme.test", "type": "USER", "role": "MEMBER"},
            ],
        },
        delegates_by_mailbox={
            "billing@acme.test": (200, {"delegates": [
                {"delegateEmail": "billing-delegates@acme.test", "verificationStatus": "accepted"},
            ]}),
        },
    )
    issues = [i for i in conn.config_issues(_ctx("billing@acme.test", "active@acme.test")) if i.code == "gmail_delegate_risk"]
    assert len(issues) == 2
    by_subject = {i.subject: i for i in issues}
    ex_issue = by_subject["ex@acme.test -> billing@acme.test"]
    arch_issue = by_subject["arch@acme.test -> billing@acme.test"]
    expected_ex_path = "billing@acme.test -> billing-delegates@acme.test -> tier2-nested@acme.test -> ex@acme.test"
    assert expected_ex_path in ex_issue.item
    assert "Workspace account is archived" in arch_issue.item
    raw = json.loads(ex_issue.raw or "{}")
    assert raw["group"] == "billing-delegates@acme.test"
    assert raw["path"] == expected_ex_path
    assert set(raw["resolved_members"]) == {"active@acme.test", "arch@acme.test", "ex@acme.test"}


def test_missing_gmail_scope_reports_coverage_gap_without_false_findings():
    conn = _make_connector(
        users=[{"id": "1", "primaryEmail": "ceo@acme.test", "suspended": False, "archived": False}],
        groups=[],
        group_members={},
        delegates_by_mailbox={"ceo@acme.test": (403, {"error": {"code": 403, "message": "insufficientPermissions"}})},
    )
    plugin = WorkspacePlugin(conn)
    issues = plugin.config_issues(_ctx("ceo@acme.test"))
    assert issues == []
    unread = plugin.config_unread()
    assert len(unread) == 1
    assert GMAIL_READONLY_SCOPE in str(unread[0])


def test_demo_data_world_emits_gmail_delegate_risk_when_leavers_enabled():
    world = DemoDataWorld(leavers=True)
    issues = world.config_issues(_ctx())
    codes = {i.code for i in issues}
    assert "gmail_delegate_risk" in codes
