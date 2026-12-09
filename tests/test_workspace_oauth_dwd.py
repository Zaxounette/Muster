"""#209: Workspace active OAuth token grants and Domain-Wide Delegation IAM verification."""

from __future__ import annotations

import json
from typing import Any

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext, TestReadContext
from muster.connectors.workspace.client import SECURITY_SCOPE, WorkspaceConnector
from muster.connectors.workspace.plugin import WorkspacePlugin
from muster.finding_types import get as get_type
from muster.spec import GrantTarget


def _connector(
    handler: Any,
    *,
    with_security: bool = True,
    with_reports: bool = False,
    oauth_allowlist: str = "",
) -> WorkspaceConnector:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(
        lambda: "dir-tok",
        "acme.test",
        client=client,
        security_token=(lambda: "sec-tok") if with_security else None,
        reports_token=(lambda: "rep-tok") if with_reports else None,
        oauth_allowlist=oauth_allowlist,
    )


def _ctx(*active: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        active_emails=frozenset(active),
    )


def test_compliant_oauth_and_dwd_grants_produce_no_findings() -> None:
    """Active managed users with OAuth tokens (and active DWD owners) never trigger findings."""
    tokens_payload = {
        "items": [
            {
                "clientId": "notion-client",
                "displayText": "Notion",
                "scopes": ["https://www.googleapis.com/auth/userinfo.email"],
            },
            {
                "clientId": "drive-app",
                "displayText": "Approved Drive App",
                "scopes": ["https://www.googleapis.com/auth/drive"],
            },
        ]
    }
    dwd_payload = {
        "items": [
            {
                "actor": {"email": "active.admin@acme.test"},
                "events": [
                    {
                        "name": "authorize",
                        "parameters": [
                            {"name": "client_id", "value": "1001-dwd"},
                            {"name": "app_name", "value": "HR Sync"},
                            {"name": "scope", "multiValue": ["https://www.googleapis.com/auth/drive"]},
                            {"name": "is_domain_wide", "boolValue": True},
                        ],
                    }
                ],
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [{"primaryEmail": "active.admin@acme.test", "suspended": False, "archived": False}]
            })
        if request.url.path.endswith("/tokens"):
            return httpx.Response(200, json=tokens_payload)
        if request.url.path.endswith("/applications/token"):
            return httpx.Response(200, json=dwd_payload)
        return httpx.Response(404)

    conn = _connector(handler, with_security=True, with_reports=True, oauth_allowlist="drive-app")
    issues = conn.config_issues(_ctx("active.admin@acme.test"))
    assert issues == []
    assert conn.config_unread() == []


def test_leaver_oauth_token_and_high_privilege_grant_detected_with_raw() -> None:
    """Active OAuth tokens on a suspended/departed user and wide-scope grants report findings with raw."""
    suspended_tokens = {
        "items": [
            {
                "clientId": "zoom-client",
                "displayText": "Zoom",
                "scopes": ["https://www.googleapis.com/auth/calendar.readonly"],
            },
            {
                "clientId": "mail-sync",
                "displayText": "Mail Sync",
                "scopes": ["https://mail.google.com/"],
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [
                    {"primaryEmail": "marco@acme.test", "suspended": True, "archived": False},
                    {"primaryEmail": "maya@acme.test", "suspended": False, "archived": False},
                ]
            })
        if request.url.path.endswith("/users/marco@acme.test/tokens"):
            return httpx.Response(200, json=suspended_tokens)
        if request.url.path.endswith("/users/maya@acme.test/tokens"):
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)

    conn = _connector(handler, with_security=True, with_reports=False)
    issues = conn.config_issues(_ctx("maya@acme.test"))
    by_code = {i.code: i for i in issues}
    assert set(by_code) == {"oauth_token_leaver", "oauth_high_privilege_grant"}
    assert by_code["oauth_token_leaver"].subject == "marco@acme.test"
    assert "Zoom" in by_code["oauth_token_leaver"].item
    assert json.loads(by_code["oauth_token_leaver"].raw or "{}") == suspended_tokens
    assert "Mail Sync" in by_code["oauth_high_privilege_grant"].subject
    assert "mail.google.com" in by_code["oauth_high_privilege_grant"].item


def test_dwd_grant_with_departed_owner_flagged_and_revoked_ignored() -> None:
    """DWD client grants with a departed authorizing owner are flagged; revoked grants are ignored."""
    dwd_payload = {
        "items": [
            {
                "actor": {"email": "elif@acme.test"},
                "events": [
                    {
                        "name": "authorize",
                        "parameters": [
                            {"name": "client_id", "value": "legacy-dwd-1"},
                            {"name": "app_name", "value": "Legacy Mail Archiver"},
                            {"name": "scope", "multiValue": ["https://mail.google.com/"]},
                        ],
                    },
                    {
                        "name": "authorize",
                        "parameters": [
                            {"name": "client_id", "value": "revoked-dwd-2"},
                            {"name": "app_name", "value": "Old Tool"},
                            {"name": "scope", "multiValue": ["https://www.googleapis.com/auth/drive"]},
                        ],
                    },
                    {
                        "name": "revoke",
                        "parameters": [{"name": "client_id", "value": "revoked-dwd-2"}],
                    },
                ],
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/applications/token"):
            return httpx.Response(200, json=dwd_payload)
        return httpx.Response(404)

    conn = _connector(handler, with_security=False, with_reports=True)
    issues = conn.config_issues(_ctx("maya@acme.test"))
    assert len(issues) == 1
    assert issues[0].code == "oauth_high_privilege_grant"
    assert "Legacy Mail Archiver" in issues[0].subject
    assert "elif@acme.test" in issues[0].item
    assert json.loads(issues[0].raw or "{}") == dwd_payload


def test_missing_scope_and_plan_gated_reads_report_gap_never_finding() -> None:
    """Missing scope (403 / no token) and plan-gated (402/412) report Stage.gap / ConfigUnread, never findings."""
    for status, expect_limit in ((403, "missing_scope"), (402, None), (412, None)):
        def handler(request: httpx.Request, code: int = status) -> httpx.Response:
            if request.url.path.endswith("/users"):
                return httpx.Response(200, json={
                    "users": [{"primaryEmail": "ann@acme.test", "suspended": True}]
                })
            if request.url.path.endswith("/users/ann@acme.test"):
                return httpx.Response(200, json={"primaryEmail": "ann@acme.test", "suspended": True})
            if request.url.path.endswith("/tokens") or request.url.path.endswith("/applications/token"):
                return httpx.Response(code, json={"error": {"message": "forbidden or plan gated"}})
            return httpx.Response(200, json={"members": []})

        conn = _connector(handler, with_security=True, with_reports=True, oauth_allowlist="drive-app")
        # config_issues: zero findings, unread recorded
        assert conn.config_issues(_ctx("maya@acme.test")) == []
        unread = conn.config_unread()
        assert len(unread) == 2
        assert {u.what for u in unread} == {"OAuth token grants", "Domain-Wide Delegation grants"}

        # test_read: unavailable, never error
        res = conn.test_read(TestReadContext(groups=()))
        tok_check = next(c for c in res.checks if c.capability == "residual")
        assert tok_check.state == "unavailable"

        # Stage.gap on _residual
        plugin = WorkspacePlugin(conn)
        stage = plugin._residual("ann@acme.test", "suspended")
        assert stage.status == "unk"
        assert stage.gap is not None and len(stage.gap) > 0
        assert stage.proof_limit == expect_limit
        if status == 403:
            assert SECURITY_SCOPE in stage.gap

    # Also verify Stage.raw preserves exact API response when tokens exist
    raw_tokens = {"items": [{"clientId": "c1", "displayText": "Notion"}]}
    raw_asps = {"items": []}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tokens"):
            return httpx.Response(200, json=raw_tokens)
        if request.url.path.endswith("/asps"):
            return httpx.Response(200, json=raw_asps)
        return httpx.Response(404)

    stage_ok = WorkspacePlugin(_connector(ok_handler))._residual("ann@acme.test", "suspended")
    assert stage_ok.status == "warn"
    assert json.loads(stage_ok.raw or "{}") == {"tokens": raw_tokens, "asps": raw_asps}
    assert GrantTarget(app="workspace", group="eng") is not None


def test_demo_data_world_and_catalog_include_oauth_and_dwd_finding_types() -> None:
    """DemoDataWorld(leavers=True) emits both new finding types and they are in finding_types.yaml."""
    for code in ("oauth_token_leaver", "oauth_high_privilege_grant"):
        ft = get_type(code)
        assert ft is not None and ft.title and ft.fix
    issues = DemoDataWorld(leavers=True).config_issues(_ctx("nyota.uhura@acme.test"))
    codes = {i.code for i in issues}
    assert {"oauth_token_leaver", "oauth_high_privilege_grant"} <= codes
