"""#215: Okta app user sync errors (OUT_OF_SYNC/ERROR) and Workspace provisioning admin SPOF."""

from __future__ import annotations

import json
from typing import Any

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace import WorkspaceConnector
from muster.finding_types import get as get_type


def _ctx(*active: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        active_emails=frozenset(active),
    )


def _okta(handler: Any, *, push_apps: str = "workspace=0oa-ws") -> OktaConnector:
    return OktaConnector(
        "https://acme.okta.test",
        "tok",
        push_apps=push_apps,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _workspace(handler: Any, *, admin: str = "okta-sync@acme.test", with_role_token: bool = True) -> WorkspaceConnector:
    return WorkspaceConnector(
        lambda: "dir-tok",
        "acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        okta_api_admin=admin,
        role_token=(lambda: "role-tok") if with_role_token else None,
    )


def test_okta_app_user_sync_error_and_refusal() -> None:
    bad_user = {
        "id": "u-kira",
        "status": "ACTIVE",
        "syncState": "OUT_OF_SYNC",
        "statusMessage": "Google Workspace license quota exceeded",
        "credentials": {"userName": "priya@acme.test"},
    }
    err_user = {
        "id": "u-geordi",
        "status": "ERROR",
        "syncState": "ERROR",
        "statusMessage": "Invalid org unit path /Missing",
        "profile": {"email": "dan@acme.test"},
    }
    ok_user = {
        "id": "u-uhura",
        "status": "ACTIVE",
        "syncState": "SYNCHRONIZED",
        "credentials": {"userName": "maya@acme.test"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/apps/0oa-ws/users":
            return httpx.Response(200, json=[bad_user, err_user, ok_user])
        if path in ("/api/v1/groups/rules", "/api/v1/mappings", "/api/v1/logs", "/api/v1/apps", "/api/v1/users"):
            return httpx.Response(200, json=[])
        if path == "/api/v1/meta/types/user":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    conn = _okta(handler)
    issues = [i for i in conn.config_issues(_ctx()) if i.code == "app_user_sync_error"]
    assert len(issues) == 2
    assert issues[0].subject == "priya@acme.test (workspace)"
    assert "OUT_OF_SYNC" in issues[0].item and "license quota" in issues[0].item
    assert json.loads(issues[0].raw or "{}")["assignment"] == bad_user
    assert issues[1].subject == "dan@acme.test (workspace)"
    assert "ERROR" in issues[1].item

    # Refused /apps/{id}/users read records ConfigUnread and emits no app_user_sync_error finding.
    def refused_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/apps/0oa-ws/users":
            return httpx.Response(403, json={"errorSummary": "Insufficient scope"})
        if request.url.path in ("/api/v1/groups/rules", "/api/v1/mappings", "/api/v1/logs", "/api/v1/apps", "/api/v1/users"):
            return httpx.Response(200, json=[])
        if request.url.path == "/api/v1/meta/types/user":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    conn_refused = _okta(refused_handler)
    assert [i for i in conn_refused.config_issues(_ctx()) if i.code == "app_user_sync_error"] == []
    assert any("app_user_sync_error" in u.codes for u in conn_refused.config_unread())


def test_workspace_provisioning_admin_spof_states() -> None:
    # 1. Healthy Super Admin -> 0 findings
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [{"id": "1", "primaryEmail": "okta-sync@acme.test", "isAdmin": True, "suspended": False}]
            })
        return httpx.Response(200, json={"items": []})

    assert _workspace(ok_handler).config_issues(_ctx("okta-sync@acme.test")) == []

    # 2. Missing admin -> provisioning_admin_broken
    def missing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={"users": []})
        return httpx.Response(404)

    missing = _workspace(missing_handler).config_issues(_ctx("maya@acme.test"))
    assert len(missing) == 1 and missing[0].code == "provisioning_admin_broken"
    assert "missing" in missing[0].item

    # 3. Suspended admin -> provisioning_admin_broken
    def suspended_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [{"id": "1", "primaryEmail": "okta-sync@acme.test", "isAdmin": True, "suspended": True}]
            })
        return httpx.Response(404)

    susp = [i for i in _workspace(suspended_handler).config_issues(_ctx("okta-sync@acme.test")) if i.code == "provisioning_admin_broken"]
    assert len(susp) == 1
    assert "suspended" in susp[0].item and json.loads(susp[0].raw or "{}")["suspended"] is True

    # 4. Demoted (isAdmin=False and no role assignment) -> provisioning_admin_broken
    def demoted_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [{"id": "1", "primaryEmail": "okta-sync@acme.test", "isAdmin": False, "suspended": False}]
            })
        if request.url.path.endswith("/roles") or request.url.path.endswith("/roleassignments"):
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)

    demoted = _workspace(demoted_handler).config_issues(_ctx("okta-sync@acme.test"))
    assert len(demoted) == 1 and demoted[0].code == "provisioning_admin_broken"
    assert "no admin privilege" in demoted[0].item

    # 5. Role read refused (403) when isAdmin=False -> ConfigUnread, no false positive
    def role_refused_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            return httpx.Response(200, json={
                "users": [{"id": "1", "primaryEmail": "okta-sync@acme.test", "isAdmin": False, "suspended": False}]
            })
        if request.url.path.endswith("/roles"):
            return httpx.Response(403, json={"error": {"message": "forbidden"}})
        return httpx.Response(404)

    ws_refused = _workspace(role_refused_handler)
    assert ws_refused.config_issues(_ctx("okta-sync@acme.test")) == []
    assert any("provisioning_admin_broken" in u.codes for u in ws_refused.config_unread())


def test_demo_data_world_and_catalog_include_app_sync_and_spof() -> None:
    for code in ("app_user_sync_error", "provisioning_admin_broken"):
        ft = get_type(code)
        assert ft is not None and ft.title and ft.fix
    codes = {i.code for i in DemoDataWorld(leavers=True).config_issues(_ctx("nyota.uhura@acme.test"))}
    assert {"app_user_sync_error", "provisioning_admin_broken"} <= codes
