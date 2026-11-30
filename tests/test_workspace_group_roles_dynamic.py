from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace.client import WorkspaceConnector
from muster.finding_types import get as get_type


def _ctx(*groups: str, gcp: bool = False) -> ConfigAuditContext:
    app = "gcp" if gcp else "workspace"
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(groups),
        grants=frozenset((app, "group", g) for g in groups),
    )


def test_217_group_unexpected_owner_flags_owner_and_manager_excludes_okta_admin() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "ada@acme.test"}]})
        if path.endswith("/groups/eng-platform@acme.test/members"):
            return httpx.Response(200, json={
                "members": [
                    {"email": "ada@acme.test", "type": "USER", "role": "OWNER"},
                    {"email": "bob@acme.test", "type": "USER", "role": "MANAGER"},
                    {"email": "carol@acme.test", "type": "USER", "role": "MEMBER"},
                    {"email": "okta-push@acme.test", "type": "USER", "role": "OWNER"},
                    {"email": "sub-group@acme.test", "type": "GROUP", "role": "MANAGER"},
                ],
            })
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        okta_api_admin="okta-push@acme.test",
    )
    issues = [i for i in ws.config_issues(_ctx("eng-platform", gcp=True)) if i.code == "group_unexpected_owner"]
    assert [(i.subject, i.severity) for i in issues] == [
        ("ada@acme.test", "high"),
        ("bob@acme.test", "high"),
    ]
    assert "OWNER" in (issues[0].item or "")
    assert "MANAGER" in (issues[1].item or "")
    assert json.loads(issues[0].raw or "{}")["member"]["role"] == "OWNER"
    assert get_type("group_unexpected_owner").short == "Unexpected group owner or manager"


def test_217_group_is_dynamic_via_cloud_identity_and_directory_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "ada@acme.test"}]})
        if path.endswith("/groups/dyn-ci@acme.test/members") or path.endswith("/groups/dyn-dir@acme.test/members") or path.endswith("/groups/static@acme.test/members"):
            return httpx.Response(200, json={"members": []})
        if path == "/v1/groups:lookup":
            gid = request.url.params.get("groupKey.id")
            if gid == "dyn-ci@acme.test":
                return httpx.Response(200, json={"name": "groups/01dyn"})
            if gid == "static@acme.test":
                return httpx.Response(200, json={"name": "groups/01static"})
            return httpx.Response(404, json={})
        if path == "/v1/groups/01dyn":
            return httpx.Response(200, json={
                "name": "groups/01dyn",
                "labels": {"cloudidentity.googleapis.com/groups.dynamic": ""},
                "dynamicGroupMetadata": {"queries": [{"query": "user.department == 'Eng'"}]},
            })
        if path == "/v1/groups/01static":
            return httpx.Response(200, json={
                "name": "groups/01static",
                "labels": {"cloudidentity.googleapis.com/groups.discussion_forum": ""},
            })
        if path.endswith("/groups/dyn-dir@acme.test"):
            return httpx.Response(200, json={
                "email": "dyn-dir@acme.test",
                "labels": {"cloudidentity.googleapis.com/groups.dynamic": ""},
            })
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    issues = [i for i in ws.config_issues(_ctx("dyn-ci", "dyn-dir", "static")) if i.code == "group_is_dynamic"]
    assert [i.subject for i in issues] == ["dyn-ci@acme.test", "dyn-dir@acme.test"]
    assert json.loads(issues[0].raw or "{}")["name"] == "groups/01dyn"
    assert get_type("group_is_dynamic").short == "Baseline targets dynamic group"


def test_217_group_contains_org_wide_direct_and_nested_customer_member() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "ada@acme.test"}]})
        if path.endswith("/groups/direct-all@acme.test/members"):
            return httpx.Response(200, json={
                "members": [{"id": "C01direct", "type": "CUSTOMER", "role": "MEMBER"}],
            })
        if path.endswith("/groups/parent@acme.test/members"):
            return httpx.Response(200, json={
                "members": [{"email": "all-staff@acme.test", "type": "GROUP", "role": "MEMBER"}],
            })
        if path.endswith("/groups/all-staff@acme.test/members"):
            return httpx.Response(200, json={
                "members": [{"id": "C01nested", "type": "CUSTOMER", "role": "MEMBER"}],
            })
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    issues = [i for i in ws.config_issues(_ctx("direct-all", "parent")) if i.code == "group_contains_org_wide"]
    assert [(i.subject, i.severity) for i in issues] == [
        ("direct-all@acme.test", "high"),
        ("parent@acme.test", "high"),
    ]
    assert "through all-staff" in (issues[1].item or "")
    raw_nested = json.loads(issues[1].raw or "{}")
    assert raw_nested["path"] == ["all-staff@acme.test"]
    assert raw_nested["member"]["type"] == "CUSTOMER"
    assert get_type("group_contains_org_wide").severity == "high"


def test_217_demo_data_world_emits_workspace_group_role_dynamic_and_org_wide_issues() -> None:
    issues = DemoDataWorld().config_issues(_ctx("eng-platform", "contractors", "support-l1", gcp=True))
    codes = {i.code for i in issues}
    assert {"group_unexpected_owner", "group_is_dynamic", "group_contains_org_wide"} <= codes
