"""Tests for Cloud Identity Free fallback, inactive admin resurrection, and break-glass 2SV (#223)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.base import Person
from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace import WorkspaceConnector


def _ws(
    *,
    users: list[dict[str, object]],
    groups: dict[str, list[dict[str, object]]] | None = None,
    roles: list[dict[str, object]] | None = None,
    assignments: list[dict[str, object]] | None = None,
    role_status: int = 200,
) -> WorkspaceConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/admin/directory/v1/users"):
            return httpx.Response(200, json={"users": users})
        if "/admin/directory/v1/groups/" in path and path.endswith("/members"):
            key = path.split("/groups/")[1].split("/members")[0]
            return httpx.Response(200, json={"members": (groups or {}).get(key, [])})
        if path.endswith("/roles"):
            return httpx.Response(role_status, json={"items": roles or []})
        if path.endswith("/roleassignments"):
            return httpx.Response(role_status, json={"items": assignments or []})
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(
        token=lambda: "dir-token",
        domain="acme.test",
        client=client,
        role_token=lambda: "role-token",
    )


def test_workspace_inactive_admin_break_glass_no_2sv_and_cloud_identity_fallback():
    conn = _ws(
        users=[
            {"id": "1", "primaryEmail": "susp-admin@acme.test", "suspended": True, "archived": False, "isAdmin": True, "isEnrolledIn2Sv": True},
            {"id": "2", "primaryEmail": "bg-no-2sv@acme.test", "suspended": False, "archived": False, "isAdmin": True, "isEnrolledIn2Sv": False},
            {"id": "3", "primaryEmail": "ci-fallback@acme.test", "suspended": False, "archived": False, "isAdmin": False, "isEnrolledIn2Sv": True},
            {"id": "4", "primaryEmail": "clean-active@acme.test", "suspended": False, "archived": False, "isAdmin": True, "isEnrolledIn2Sv": True},
        ],
        roles=[{"roleId": "r1", "roleName": "_SEED_ADMIN_ROLE", "isSuperAdminRole": True}],
        assignments=[{"roleId": "r1", "assigneeType": "user", "assignedTo": "1"}],
    )
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        active_emails=frozenset({"bg-no-2sv@acme.test", "clean-active@acme.test"}),
    )
    issues = conn.config_issues(ctx)
    by_code = {(i.code, i.subject): i for i in issues}
    assert ("inactive_admin_role", "susp-admin@acme.test") in by_code
    assert "Super Admin" in by_code[("inactive_admin_role", "susp-admin@acme.test")].item
    assert ("break_glass_no_2sv", "bg-no-2sv@acme.test") in by_code
    assert ("cloud_identity_fallback", "ci-fallback@acme.test") in by_code
    assert ("cloud_identity_fallback", "clean-active@acme.test") not in by_code
    raw = json.loads(by_code[("break_glass_no_2sv", "bg-no-2sv@acme.test")].raw or "{}")
    assert raw["isAdmin"] is True and raw["isEnrolledIn2Sv"] is False


def test_suspended_in_privileged_group_and_missing_role_scope_coverage_gap():
    conn = _ws(
        users=[
            {"id": "1", "primaryEmail": "susp-member@acme.test", "suspended": True, "archived": False, "isAdmin": False},
            {"id": "2", "primaryEmail": "active-member@acme.test", "suspended": False, "archived": False, "isAdmin": False},
        ],
        groups={
            "gcp-admins@acme.test": [
                {"email": "susp-member@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "active-member@acme.test", "type": "USER", "role": "MEMBER"},
            ],
        },
        role_status=403,
    )
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"gcp-admins"}),
        grants=frozenset({("gcp", "group", "gcp-admins")}),
        active_emails=frozenset({"active-member@acme.test"}),
    )
    issues = conn.config_issues(ctx)
    assert [(i.code, i.subject) for i in issues] == [
        ("suspended_in_privileged_group", "susp-member@acme.test"),
    ]
    assert "gcp-admins@acme.test" in issues[0].item
    unread = conn.config_unread()
    assert any("inactive_admin_role" in u.codes for u in unread)


def test_okta_inactive_admin_role_and_coverage_gap():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/iam/assignees/users":
            return httpx.Response(403, json={"errorSummary": "Forbidden"})
        return httpx.Response(200, json=[])

    conn = OktaConnector("https://acme.okta.com", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    conn._people = [
        Person("u1", "Leaver Admin", "leaver@acme.test", "suspended", {}, privilege="Super Administrator"),
        Person("u2", "Active Admin", "active@acme.test", "active", {}, privilege="Super Administrator"),
    ]
    # Trigger privilege_unread from _admin_roles()
    conn._admin_roles()
    issues = conn.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    assert [(i.code, i.subject) for i in issues] == [("inactive_admin_role", "leaver@acme.test")]
    assert conn.privilege_unread() is not None


def test_demo_data_world_emits_223_codes_when_leavers_enabled():
    world = DemoDataWorld(leavers=True)
    issues = world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    codes = {i.code for i in issues}
    assert {"inactive_admin_role", "break_glass_no_2sv", "cloud_identity_fallback", "suspended_in_privileged_group"} <= codes
