from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace.client import DRIVE_READONLY_SCOPE, WorkspaceConnector
from muster.finding_types import get as get_type


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_260_workspace_sheet_iam_risk_flags_direct_and_nested_group_members() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "active@acme.test", "suspended": False},
                {"primaryEmail": "leaver@acme.test", "suspended": False},
                {"primaryEmail": "susp@acme.test", "suspended": True},
            ]})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [
                {"email": "finance@acme.test"},
                {"email": "finance-nested@acme.test"},
            ]})
        if path == "/admin/directory/v1/groups/finance@acme.test/members":
            return httpx.Response(200, json={"members": [
                {"type": "USER", "email": "active@acme.test"},
                {"type": "GROUP", "email": "finance-nested@acme.test"},
            ]})
        if path == "/admin/directory/v1/groups/finance-nested@acme.test/members":
            return httpx.Response(200, json={"members": [
                {"type": "USER", "email": "susp@acme.test"},
            ]})
        if path == "/drive/v3/drives":
            return httpx.Response(200, json={"drives": []})
        if path == "/drive/v3/files":
            return httpx.Response(200, json={"files": [
                {
                    "id": "sheet-1",
                    "name": "Q4 Compensation",
                    "mimeType": "application/vnd.google-apps.spreadsheet",
                },
            ]})
        if path == "/drive/v3/files/sheet-1/permissions":
            return httpx.Response(200, json={"permissions": [
                {"id": "p1", "type": "user", "role": "writer", "emailAddress": "active@acme.test"},
                {"id": "p2", "type": "user", "role": "reader", "emailAddress": "leaver@acme.test"},
                {"id": "p3", "type": "user", "role": "commenter", "emailAddress": "contractor@partner.test"},
                {"id": "p4", "type": "group", "role": "writer", "emailAddress": "finance@acme.test"},
            ]})
        raise AssertionError(path)

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        drive_token=lambda: "drv-tok",
    )
    issues = [i for i in ws.config_issues(_ctx("active@acme.test")) if i.code == "workspace_sheet_iam_risk"]
    assert len(issues) == 3

    by_subject = {i.subject: i for i in issues}
    assert "leaver@acme.test -> Q4 Compensation" in by_subject
    assert "contractor@partner.test -> Q4 Compensation" in by_subject
    assert "susp@acme.test -> Q4 Compensation" in by_subject
    assert "active@acme.test -> Q4 Compensation" not in by_subject

    group_issue = by_subject["susp@acme.test -> Q4 Compensation"]
    assert "Q4 Compensation -> finance@acme.test -> finance-nested@acme.test -> susp@acme.test" in group_issue.item

    raw_payload = json.loads(group_issue.raw or "{}")
    assert raw_payload["sheet"]["id"] == "sheet-1"
    assert raw_payload["group"] == "finance@acme.test"
    assert raw_payload["path"] == "Q4 Compensation -> finance@acme.test -> finance-nested@acme.test -> susp@acme.test"
    assert get_type("workspace_sheet_iam_risk").short == "Sheet access risk"


def test_260_workspace_sheet_iam_risk_coverage_gap_on_403() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "active@acme.test"}]})
        if path == "/drive/v3/drives":
            return httpx.Response(200, json={"drives": []})
        if path == "/drive/v3/files":
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        drive_token=lambda: "drv-tok",
    )
    assert ws.config_issues(_ctx("active@acme.test")) == []
    unread = ws.config_unread()
    assert len(unread) == 1
    assert unread[0].codes == ("workspace_sheet_iam_risk",)
    assert DRIVE_READONLY_SCOPE in unread[0].reason


def test_260_demo_data_world_emits_workspace_sheet_iam_risk() -> None:
    world = DemoDataWorld(leavers=True)
    issues = [i for i in world.config_issues(_ctx()) if i.code == "workspace_sheet_iam_risk"]
    assert len(issues) == 1
    assert issues[0].app == "workspace"
    assert "Q4 Board Pack" in issues[0].subject
