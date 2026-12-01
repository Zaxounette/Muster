"""Tests for GCP broad SA impersonation and external-domain IAM principals (#247)."""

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


def _plugin_with_policies(policies: list[dict], *, domain: str = "acme.test") -> GcpPlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={"results": policies})
        if path == "/v2/entries:list":
            return httpx.Response(200, json={"entries": []})
        if path.startswith("/v1/roles/"):
            return httpx.Response(200, json={"includedPermissions": []})
        return httpx.Response(404, json={})

    conn = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return GcpPlugin(conn, _EmptyGroups(), organization="111", workspace_domain=domain)


def test_broad_sa_impersonation_across_scopes() -> None:
    policies = [
        {
            "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
            "policy": {"bindings": [
                {"role": "roles/iam.serviceAccountTokenCreator", "members": ["user:a@acme.test"]},
                {"role": "roles/viewer", "members": ["group:eng@acme.test"]},
            ]},
        },
        {
            "resource": "//cloudresourcemanager.googleapis.com/folders/222",
            "policy": {"bindings": [
                {"role": "roles/iam.serviceAccountKeyAdmin", "members": ["group:ops@acme.test"]},
            ]},
        },
        {
            "resource": "//cloudresourcemanager.googleapis.com/organizations/111",
            "policy": {"bindings": [
                {"role": "roles/iam.serviceAccountAdmin", "members": ["serviceAccount:ci@p1.iam.gserviceaccount.com"]},
            ]},
        },
    ]
    plugin = _plugin_with_policies(policies)
    ctx = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), scopes=frozenset({"projects/p1"}))
    issues = [i for i in plugin.config_issues(ctx) if i.code == "gcp_broad_sa_impersonation"]
    assert len(issues) == 3
    subjects = {i.subject for i in issues}
    assert subjects == {
        "user:a@acme.test · roles/iam.serviceAccountTokenCreator on projects/p1",
        "group:ops@acme.test · roles/iam.serviceAccountKeyAdmin on folders/222",
        "serviceAccount:ci@p1.iam.gserviceaccount.com · roles/iam.serviceAccountAdmin on organizations/111",
    }
    assert json.loads(issues[0].raw or "{}")["role"].startswith("roles/iam.serviceAccount")


def test_external_iam_principal_filters_internal_and_google_managed_sas() -> None:
    policies = [
        {
            "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
            "policy": {"bindings": [
                {
                    "role": "roles/editor",
                    "members": [
                        "user:alice@acme.test",
                        "group:eng@acme.test",
                        "serviceAccount:ci@p1.iam.gserviceaccount.com",
                        "serviceAccount:123456@cloudservices.gserviceaccount.com",
                        "serviceAccount:service-123@gcp-sa-compute.iam.gserviceaccount.com",
                        "user:bob@evil.test",
                        "group:sec@partner.test",
                        "serviceAccount:ext@evil-proj.iam.gserviceaccount.com",
                    ],
                },
            ]},
        },
    ]
    plugin = _plugin_with_policies(policies, domain="acme.test")
    ctx = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), scopes=frozenset({"projects/p1"}))
    issues = [i for i in plugin.config_issues(ctx) if i.code == "gcp_external_iam_principal"]
    assert {i.subject for i in issues} == {
        "user:bob@evil.test · roles/editor on projects/p1",
        "group:sec@partner.test · roles/editor on projects/p1",
        "serviceAccount:ext@evil-proj.iam.gserviceaccount.com · roles/editor on projects/p1",
    }
    assert json.loads(issues[0].raw or "{}")["role"] == "roles/editor"


def test_catalog_and_demo_data_world_include_247_codes() -> None:
    for code in ("gcp_broad_sa_impersonation", "gcp_external_iam_principal"):
        assert get_type(code) is not None
    world = DemoDataWorld(leavers=True)
    codes = {i.code for i in world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))}
    assert {"gcp_broad_sa_impersonation", "gcp_external_iam_principal"} <= codes
