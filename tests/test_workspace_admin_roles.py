"""#56: Workspace admin role assignments (direct vs group, custom roles, missing scope, edition limit)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from muster.connectors.plugin import CompositeWorld
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.directory import refresh_directory
from muster.identity import admin_issues, privilege_unread_issues
from muster.models import Base


def _workspace_mock(
    *,
    roles: list[dict] | None = None,
    assignments: list[dict] | None = None,
    role_status: int = 200,
    users: list[dict] | None = None,
    groups: list[dict] | None = None,
    group_members: dict[str, list[dict]] | None = None,
    reports_items: list[dict] | None = None,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": users or []})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": groups or []})
        if "/groups/" in path and path.endswith("/members"):
            group_email = path.split("/groups/")[1].split("/members")[0]
            return httpx.Response(200, json={"members": (group_members or {}).get(group_email, [])})
        if path.endswith("/roles"):
            if role_status != 200:
                return httpx.Response(role_status, text="insufficientPermissions")
            return httpx.Response(200, json={"items": roles or []})
        if path.endswith("/roleassignments"):
            if role_status != 200:
                return httpx.Response(role_status, text="insufficientPermissions")
            return httpx.Response(200, json={"items": assignments or []})
        if "/applications/admin" in path:
            return httpx.Response(200, json={"items": reports_items or []})
        return httpx.Response(404, json={})

    return httpx.Client(transport=httpx.MockTransport(handler))


def _sync_and_collect(plugin: WorkspacePlugin, now: datetime) -> tuple[list, list]:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    class _NoIdp:
        def people(self):
            return []

        def group_members(self, group: str):
            return set()

        def push_mapping(self, group: str, app: str | None = None):
            raise NotImplementedError

        def rule_status(self, baseline_id: str, group: str | None = None):
            return "active"

    world = CompositeWorld(_NoIdp(), {"workspace": plugin}, owners={"workspace": "workspace"}, instances={"workspace": plugin})

    with Session(engine) as session:
        refresh_directory(session, world, "default", now=now)
        session.commit()
        issues = admin_issues(session, "default")
        unread = privilege_unread_issues(world)
    return issues, unread


def test_workspace_super_admin_direct_custom_role_and_group_assignment():
    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC).replace(tzinfo=None)
    users = [
        {"id": "u1", "primaryEmail": "alice@example.com", "name": {"fullName": "Alice"}, "isAdmin": True, "customerId": "C01"},
        {"id": "u2", "primaryEmail": "bob@example.com", "name": {"fullName": "Bob"}, "isDelegatedAdmin": True, "customerId": "C01"},
        {"id": "u3", "primaryEmail": "carol@example.com", "name": {"fullName": "Carol"}, "isAdmin": False, "isDelegatedAdmin": False, "customerId": "C01"},
    ]
    groups = [{"id": "g1", "email": "helpdesk-admins@example.com", "name": "Helpdesk Admins"}]
    group_members = {"helpdesk-admins@example.com": [{"email": "bob@example.com", "type": "USER"}]}
    roles = [
        {"roleId": "101", "roleName": "_SEED_ADMIN_ROLE", "isSuperAdminRole": True},
        {"roleId": "102", "roleName": "Help Desk Admin", "isSuperAdminRole": False},
        {"roleId": "103", "roleName": "Custom Billing Viewer", "isSuperAdminRole": False, "isSystemRole": False},
    ]
    assignments = [
        {"roleAssignmentId": "a1", "roleId": "101", "assignedTo": "u1", "assigneeType": "user"},
        {"roleAssignmentId": "a2", "roleId": "102", "assignedTo": "g1", "assigneeType": "group"},
        {"roleAssignmentId": "a3", "roleId": "103", "assignedTo": "u3", "assigneeType": "user"},
    ]
    reports = [
        {
            "id": {"time": "2026-11-20T10:00:00Z", "uniqueQualifier": "ev1"},
            "actor": {"email": "sec-admin@example.com"},
            "events": [{"name": "ASSIGN_ROLE", "parameters": [{"name": "USER_EMAIL", "value": "alice@example.com"}]}],
        },
        {
            "id": {"time": "2026-11-21T10:00:00Z", "uniqueQualifier": "ev2"},
            "actor": {"email": "okta-push@example.com"},
            "events": [{"name": "ASSIGN_ROLE", "parameters": [{"name": "GROUP_EMAIL", "value": "helpdesk-admins@example.com"}]}],
        },
    ]
    client = _workspace_mock(
        roles=roles, assignments=assignments, users=users, groups=groups,
        group_members=group_members, reports_items=reports,
    )
    conn = WorkspaceConnector(
        lambda: "tok", "example.com", client=client,
        reports_token=lambda: "rep", role_token=lambda: "role",
    )
    issues, unread = _sync_and_collect(WorkspacePlugin(conn), now)
    assert unread == []
    by_who = {issue.shown: issue for _pid, issue in issues}

    assert by_who["alice@example.com"].severity == "high"
    assert "Super Admin" in by_who["alice@example.com"].item
    assert "Given directly" in by_who["alice@example.com"].item
    assert "sec-admin@example.com on 2026-11-20" in by_who["alice@example.com"].item

    assert by_who["bob@example.com"].severity is None  # catalog default: medium
    assert "Help Desk Admin" in by_who["bob@example.com"].item
    assert "Given through group helpdesk-admins@example.com" in by_who["bob@example.com"].item
    assert "okta-push@example.com on 2026-11-21" in by_who["bob@example.com"].item

    assert by_who["carol@example.com"].severity == "high"
    assert "Custom Billing Viewer" in by_who["carol@example.com"].item
    assert "Given directly" in by_who["carol@example.com"].item


def test_workspace_missing_role_scope_reports_admin_role_not_read():
    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC).replace(tzinfo=None)
    users = [{"id": "u1", "primaryEmail": "alice@example.com", "name": {"fullName": "Alice"}, "isAdmin": True}]
    client = _workspace_mock(role_status=403, users=users)
    conn = WorkspaceConnector(lambda: "tok", "example.com", client=client, role_token=lambda: "role")
    issues, unread = _sync_and_collect(WorkspacePlugin(conn), now)

    assert len(unread) == 1
    pid, issue = unread[0]
    assert pid == "workspace"
    assert issue.code == "admin_role_not_read"
    assert issue.app == "workspace"
    assert "HTTP 403" in issue.item
    # Fallback still preserves super admin flag
    assert len(issues) == 1


def test_workspace_edition_without_group_based_assignment_lowers_severity():
    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC).replace(tzinfo=None)
    users = [{"id": "u1", "primaryEmail": "alice@example.com", "name": {"fullName": "Alice"}, "isAdmin": True}]
    roles = [{"roleId": "101", "roleName": "_SEED_ADMIN_ROLE", "isSuperAdminRole": True}]
    assignments = [{"roleAssignmentId": "a1", "roleId": "101", "assignedTo": "u1", "assigneeType": "user"}]
    client = _workspace_mock(roles=roles, assignments=assignments, users=users)
    conn = WorkspaceConnector(
        lambda: "tok", "example.com", client=client,
        role_token=lambda: "role", group_admin_roles_supported=False,
    )
    issues, unread = _sync_and_collect(WorkspacePlugin(conn), now)
    assert unread == []
    assert len(issues) == 1
    _pid, issue = issues[0]
    assert issue.severity == "low"
    assert "group-based assignment not supported on this edition" in issue.item
    raw = json.loads(issue.raw or "{}")
    assert raw["privilege"] == "Super Admin"
