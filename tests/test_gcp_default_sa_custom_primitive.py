"""Tests for GCP default SA privilege, custom role escalation, and standing Owner/Editor (#258)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


class _EmptyGroups:
    def group_members(self, group: str) -> set[str]:
        return set()


def _plugin(policies: list[dict], custom_roles: dict[str, list[str] | int] | None = None) -> GcpPlugin:
    role_map = custom_roles or {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={"results": policies})
        if path == "/v2/entries:list":
            return httpx.Response(200, json={"entries": []})
        if path.startswith("/v1/"):
            role_name = path.removeprefix("/v1/").replace("%2F", "/")
            if role_name in role_map:
                val = role_map[role_name]
                if isinstance(val, int):
                    return httpx.Response(val, json={"error": {"message": "Permission denied"}})
                return httpx.Response(200, json={"includedPermissions": val})
            return httpx.Response(200, json={"includedPermissions": []})
        return httpx.Response(404, json={})

    conn = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return GcpPlugin(conn, _EmptyGroups(), organization="111")


def test_default_sa_privileged_and_primitive_owner_editor() -> None:
    policies = [
        {
            "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
            "policy": {"bindings": [
                {
                    "role": "roles/editor",
                    "members": [
                        "serviceAccount:123456-compute@developer.gserviceaccount.com",
                        "serviceAccount:custom-ci@p1.iam.gserviceaccount.com",
                        "group:eng@acme.test",
                    ],
                },
                {
                    "role": "roles/owner",
                    "members": [
                        "serviceAccount:p1@appspot.gserviceaccount.com",
                        "user:bob@acme.test",
                    ],
                },
            ]},
        },
    ]
    plugin = _plugin(policies)
    ctx = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), scopes=frozenset({"projects/p1"}))
    issues = plugin.config_issues(ctx)
    dsa = [i for i in issues if i.code == "gcp_default_sa_privileged"]
    assert {i.subject for i in dsa} == {
        "serviceAccount:123456-compute@developer.gserviceaccount.com · roles/editor on projects/p1",
        "serviceAccount:p1@appspot.gserviceaccount.com · roles/owner on projects/p1",
    }
    assert "root cause: default service account holds" in dsa[0].item

    prim = [i for i in issues if i.code == "gcp_primitive_owner_editor_binding"]
    assert {i.subject for i in prim} == {
        "group:eng@acme.test · roles/editor on projects/p1",
        "user:bob@acme.test · roles/owner on projects/p1",
    }
    assert json.loads(prim[0].raw or "{}")["role"] in ("roles/editor", "roles/owner")


def test_custom_role_escalation_and_refusal() -> None:
    policies = [
        {
            "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
            "policy": {"bindings": [
                {"role": "projects/p1/roles/deployer", "members": ["group:ci@acme.test"]},
                {"role": "projects/p1/roles/safeViewer", "members": ["group:viewers@acme.test"]},
                {"role": "organizations/111/roles/refusedRole", "members": ["group:ops@acme.test"]},
            ]},
        },
    ]
    custom_roles = {
        "projects/p1/roles/deployer": ["storage.objects.get", "iam.serviceAccounts.actAs", "resourcemanager.projects.setIamPolicy"],
        "projects/p1/roles/safeViewer": ["storage.objects.get", "compute.instances.list"],
        "organizations/111/roles/refusedRole": 403,
    }
    plugin = _plugin(policies, custom_roles)
    ctx = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), scopes=frozenset({"projects/p1"}))
    issues = [i for i in plugin.config_issues(ctx) if i.code == "gcp_custom_role_escalation"]
    assert len(issues) == 1
    assert issues[0].subject == "projects/p1/roles/deployer on projects/p1"
    assert "iam.serviceAccounts.actAs" in issues[0].item
    assert any("gcp_custom_role_escalation" in u.codes for u in plugin.config_unread())


def test_catalog_and_demo_data_world_include_258_codes() -> None:
    for code in ("gcp_default_sa_privileged", "gcp_custom_role_escalation", "gcp_primitive_owner_editor_binding"):
        assert get_type(code) is not None
    world = DemoDataWorld(leavers=True)
    codes = {i.code for i in world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))}
    assert {"gcp_default_sa_privileged", "gcp_custom_role_escalation", "gcp_primitive_owner_editor_binding"} <= codes
