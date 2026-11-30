from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_248_gcp_public_iam_binding_flags_all_users_and_all_authenticated_users() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={
                "results": [{
                    "resource": "//cloudresourcemanager.googleapis.com/projects/prod-app",
                    "policy": {"bindings": [
                        {
                            "role": "roles/viewer",
                            "members": [
                                "allUsers",
                                "allAuthenticatedUsers",
                                "group:eng@acme.test",
                            ],
                        },
                        {
                            "role": "roles/storage.objectViewer",
                            "members": ["allUsers"],
                            "condition": {
                                "title": "public-bucket",
                                "expression": "resource.name.startsWith('projects/_/buckets/public')",
                            },
                        },
                        {
                            "role": "roles/editor",
                            "members": ["group:platform@acme.test"],
                        },
                    ]},
                }],
            })
        if path.startswith("/v1/roles/"):
            return httpx.Response(200, json={"includedPermissions": []})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="111", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx()) if i.code == "gcp_public_iam_binding"]
    assert len(issues) == 3

    by_subject = {i.subject: i for i in issues}
    assert "allUsers · roles/viewer on projects/prod-app" in by_subject
    assert "allAuthenticatedUsers · roles/viewer on projects/prod-app" in by_subject
    assert "allUsers · roles/storage.objectViewer on projects/prod-app" in by_subject

    cond_issue = by_subject["allUsers · roles/storage.objectViewer on projects/prod-app"]
    assert "condition:" in cond_issue.item

    raw_payload = json.loads(by_subject["allUsers · roles/viewer on projects/prod-app"].raw or "{}")
    assert raw_payload["member"] == "allUsers"
    assert raw_payload["role"] == "roles/viewer"
    assert raw_payload["binding"]["members"] == ["allUsers", "allAuthenticatedUsers", "group:eng@acme.test"]

    ft = get_type("gcp_public_iam_binding")
    assert ft.short == "Public IAM binding"
    assert "allUsers or allAuthenticatedUsers on the IAM binding" in ft.description


def test_248_gcp_public_iam_binding_ignores_normal_org_bindings() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={
                "results": [{
                    "resource": "//cloudresourcemanager.googleapis.com/projects/prod-app",
                    "policy": {"bindings": [
                        {"role": "roles/viewer", "members": ["group:eng@acme.test", "serviceAccount:ci@prod.iam.gserviceaccount.com"]},
                    ]},
                }],
            })
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="111", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx()) if i.code == "gcp_public_iam_binding"]
    assert issues == []


def test_248_demo_data_world_emits_gcp_public_iam_binding() -> None:
    world = DemoDataWorld(leavers=True)
    issues = [i for i in world.config_issues(_ctx()) if i.code == "gcp_public_iam_binding"]
    assert len(issues) == 1
    assert issues[0].app == "gcp"
    assert "allAuthenticatedUsers" in issues[0].subject
