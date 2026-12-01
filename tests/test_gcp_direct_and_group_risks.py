"""Tests for #57 (GCP direct user bindings) and #58 (Workspace who-can-add & member attribution)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx

from muster.connectors.base import Person
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ChangeEvent, ConfigAuditContext
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.finding_types import get as get_type
from muster.spec import GrantTarget


def _gcp_plugin(handler, org: str = "111") -> GcpPlugin:
    connector = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return GcpPlugin(connector, groups=None, expansion=None, organization=org, asset_connector=connector)  # type: ignore[arg-type]


def test_57_direct_user_bindings_org_folder_project_condition_d2_dedup_and_exclusions() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={
                "results": [
                    {
                        "resource": "//cloudresourcemanager.googleapis.com/organizations/111",
                        "policy": {"bindings": [
                            {"role": "roles/resourcemanager.organizationAdmin", "members": ["user:OrgAdmin@acme.test"]},
                        ]},
                    },
                    {
                        "resource": "//cloudresourcemanager.googleapis.com/folders/222",
                        "policy": {"bindings": [
                            {"role": "roles/viewer", "members": [
                                "user:folder-user@acme.test",
                                "serviceAccount:ci@p1.iam.gserviceaccount.com",
                                "principal://iam.googleapis.com/locations/global/workforcePools/p/subject/u1",
                            ]},
                        ]},
                    },
                    {
                        "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
                        "policy": {"bindings": [
                            # Owned by D2 (non-conditional on baseline target projects/p1 + roles/viewer): must NOT duplicate
                            {"role": "roles/viewer", "members": ["user:d2-dup@acme.test"]},
                            # Conditional binding on same target: MUST be reported with condition text
                            {
                                "role": "roles/viewer",
                                "members": ["user:cond-user@acme.test"],
                                "condition": {"title": "temp", "expression": "request.time < timestamp('2027-01-01T00:00:00Z')"},
                            },
                        ]},
                    },
                ],
            })
        if path == "/v1/roles/resourcemanager.organizationAdmin":
            return httpx.Response(200, json={"includedPermissions": ["resourcemanager.organizations.setIamPolicy"]})
        if path == "/v1/roles/viewer":
            return httpx.Response(200, json={"includedPermissions": ["resourcemanager.projects.get"]})
        if path == "/v2/entries:list":
            return httpx.Response(200, json={"entries": [{
                "protoPayload": {
                    "methodName": "SetIamPolicy",
                    "resourceName": "organizations/111",
                    "authenticationInfo": {"principalEmail": "sec-admin@acme.test"},
                    "serviceData": {"policyDelta": {"bindingDeltas": [
                        {"action": "ADD", "role": "roles/resourcemanager.organizationAdmin", "member": "user:OrgAdmin@acme.test"},
                    ]}},
                },
            }]})
        return httpx.Response(404, json={})

    context = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng-platform"}),
        target_bindings=frozenset({("gcp", "group", "projects/p1", "roles/viewer")}),
    )
    plugin = _gcp_plugin(handler)
    issues = plugin.config_issues(context)
    assert plugin.config_unread() == []
    by_sub = {i.subject: i for i in issues}
    assert set(by_sub) == {
        "orgadmin@acme.test · roles/resourcemanager.organizationAdmin on organizations/111",
        "folder-user@acme.test · roles/viewer on folders/222",
        "cond-user@acme.test · roles/viewer on projects/p1",
    }
    assert by_sub["orgadmin@acme.test · roles/resourcemanager.organizationAdmin on organizations/111"].severity == "high"
    assert "added by sec-admin@acme.test" in by_sub["orgadmin@acme.test · roles/resourcemanager.organizationAdmin on organizations/111"].item
    assert by_sub["folder-user@acme.test · roles/viewer on folders/222"].severity is None
    assert get_type("direct_user_bindings").severity == "medium"
    assert "condition: request.time < timestamp('2027-01-01T00:00:00Z')" in by_sub["cond-user@acme.test · roles/viewer on projects/p1"].item


def test_57_missing_cloudasset_permission_reports_config_unread() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(403, json={"error": {"code": 403, "message": "Permission denied"}})
        return httpx.Response(404, json={})

    plugin = _gcp_plugin(handler)
    issues = plugin.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    assert issues == []
    unread = plugin.config_unread()
    assert len(unread) == 1
    assert unread[0].what == "direct user bindings"
    assert "cloudasset.assets.searchAllIamPolicies" in unread[0].reason
    assert unread[0].codes == ("direct_user_bindings",)


def _workspace_plugin(
    who_can_moderate: str = "NONE",
    who_can_add: str = "NONE_CAN_ADD",
    okta_api_admin: str = "okta-sync@acme.test",
    events: list[dict] | None = None,
    nested: bool = False,
) -> WorkspacePlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/admin/directory/v1/users":
            return httpx.Response(200, json={"users": [{"primaryEmail": "ada@acme.test", "suspended": False}]})
        if path == "/admin/directory/v1/users/ada@acme.test":
            return httpx.Response(200, json={"primaryEmail": "ada@acme.test", "suspended": False, "archived": False})
        if path == "/admin/directory/v1/groups/eng-platform@acme.test/members":
            if nested:
                return httpx.Response(200, json={"members": [{"email": "sub-team@acme.test", "type": "GROUP"}]})
            return httpx.Response(200, json={"members": [{"email": "ada@acme.test", "type": "USER"}]})
        if path == "/admin/directory/v1/groups/sub-team@acme.test/members":
            return httpx.Response(200, json={"members": [{"email": "ada@acme.test", "type": "USER"}]})
        if path.startswith("/admin/directory/v1/groups/") and path.endswith("/members"):
            return httpx.Response(200, json={"members": []})
        if path == "/groups/v1/groups/eng-platform@acme.test":
            return httpx.Response(200, json={
                "email": "eng-platform@acme.test",
                "whoCanJoin": "INVITED_CAN_JOIN",
                "allowExternalMembers": "false",
                "whoCanModerateMembers": who_can_moderate,
                "whoCanAdd": who_can_add,
            })
        if path == "/admin/reports/v1/activity/users/all/applications/admin":
            return httpx.Response(200, json={"items": events or []})
        if path == "/admin/reports/v1/activity/users/all/applications/groups_enterprise":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404, json={})

    connector = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        reports_token=lambda: "rep-tok",
        settings_token=lambda: "set-tok",
        okta_api_admin=okta_api_admin,
    )
    return WorkspacePlugin(connector)


def test_58_group_who_can_add_owners_vs_managers_only() -> None:
    context = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng-platform"}),
        grants=frozenset({("gcp", "group", "eng-platform")}),
    )
    owners_issues = _workspace_plugin(who_can_moderate="OWNERS_ONLY", okta_api_admin="").config_issues(context)
    assert [(i.code, i.subject, i.severity) for i in owners_issues] == [
        ("group_who_can_add", "eng-platform@acme.test", "high"),
    ]
    assert get_type("group_who_can_add").severity == "medium"

    managers_only = _workspace_plugin(who_can_moderate="NONE", who_can_add="ALL_MANAGERS_CAN_ADD", okta_api_admin="").config_issues(context)
    assert managers_only == []


def test_58_member_add_attribution_okta_person_nested_and_outside_retention() -> None:
    now = datetime.now(UTC) - timedelta(hours=1)
    person = Person(id="p1", email="ada@acme.test", name="Ada", status="active", attributes={})
    target = GrantTarget(app="workspace", group="eng-platform")

    # 1. Added by Okta API admin -> "Added by Okta" (no person actor flag)
    okta_ev = [{
        "id": {"time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "uniqueQualifier": "1"},
        "actor": {"email": "okta-sync@acme.test"},
        "events": [{"name": "ADD_GROUP_MEMBER", "parameters": [
            {"name": "GROUP_EMAIL", "value": "eng-platform@acme.test"},
            {"name": "USER_EMAIL", "value": "ada@acme.test"},
        ]}],
    }]
    obs_okta = _workspace_plugin(events=okta_ev).observe(target, person)
    added_okta = [s for s in obs_okta.stages if s.kind == "evidence"][0]
    assert added_okta.name == "Added by"
    assert added_okta.detail == "Added by Okta"
    assert added_okta.proof_limit is None

    # 2. Added by a person -> flags actor email
    human_ev = [{
        "id": {"time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "uniqueQualifier": "2"},
        "actor": {"email": "manager@acme.test"},
        "events": [{"name": "ADD_GROUP_MEMBER", "parameters": [
            {"name": "GROUP_EMAIL", "value": "eng-platform@acme.test"},
            {"name": "USER_EMAIL", "value": "ada@acme.test"},
        ]}],
    }]
    obs_human = _workspace_plugin(events=human_ev).observe(target, person)
    added_human = [s for s in obs_human.stages if s.kind == "evidence"][0]
    assert added_human.detail == "Added by manager@acme.test"
    assert added_human.proof_limit is None
    assert json.loads(added_human.raw or "{}")["actor"]["email"] == "manager@acme.test"

    # 3. Added to a nested group (C3) -> attributed to the parent group
    nested_ev = [{
        "id": {"time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "uniqueQualifier": "3"},
        "actor": {"email": "owner@acme.test"},
        "events": [{"name": "ADD_GROUP_MEMBER", "parameters": [
            {"name": "GROUP_EMAIL", "value": "sub-team@acme.test"},
            {"name": "USER_EMAIL", "value": "ada@acme.test"},
        ]}],
    }]
    obs_nested = _workspace_plugin(events=nested_ev, nested=True).observe(target, person)
    added_nested = [s for s in obs_nested.stages if s.kind == "evidence"][0]
    assert added_nested.detail == "Added by owner@acme.test"

    # 4. Outside retention window -> proof limit
    obs_old = _workspace_plugin(events=[]).observe(target, person)
    added_old = [s for s in obs_old.stages if s.kind == "evidence"][0]
    assert added_old.proof_limit == "usage_not_observed"

    # 5. Direct ChangeEvent from groups_enterprise report also works
    conn = _workspace_plugin()._connector
    kind, detail, _ = conn.member_add_attribution(
        "eng-platform", "ada@acme.test",
        events=[ChangeEvent("e1", now.replace(tzinfo=None), "peer@acme.test", "add_member",
                            "add_member", ("eng-platform@acme.test",), ("ada@acme.test",))],
    )
    assert kind == "person"
    assert detail == "Added by peer@acme.test"
