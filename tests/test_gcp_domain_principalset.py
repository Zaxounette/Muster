"""Tests for GCP domain-wide IAM bindings and wildcard principalSet:// bindings (#265)."""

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


def _plugin(policies: list[dict]) -> GcpPlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={"results": policies})
        if path == "/v2/entries:list":
            return httpx.Response(200, json={"entries": []})
        return httpx.Response(404, json={})

    conn = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return GcpPlugin(conn, _EmptyGroups(), organization="111")


def test_domain_wide_and_wildcard_principalset_bindings() -> None:
    policies = [
        {
            "resource": "//cloudresourcemanager.googleapis.com/projects/p1",
            "policy": {"bindings": [
                {"role": "roles/viewer", "members": ["domain:acme.test"]},
                {
                    "role": "roles/storage.objectViewer",
                    "members": [
                        "principalSet://iam.googleapis.com/locations/global/workforcePools/okta/*",
                        "principalSet://iam.googleapis.com/locations/global/workforcePools/okta/group/eng",
                    ],
                },
            ]},
        },
    ]
    plugin = _plugin(policies)
    ctx = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), scopes=frozenset({"projects/p1"}))
    issues = plugin.config_issues(ctx)
    dom = [i for i in issues if i.code == "gcp_domain_wide_iam_binding"]
    assert len(dom) == 1
    assert dom[0].subject == "domain:acme.test · roles/viewer on projects/p1"
    assert "acme.test" in dom[0].item
    assert json.loads(dom[0].raw or "{}")["member"] == "domain:acme.test"

    ps = [i for i in issues if i.code == "gcp_broad_principalset_wildcard"]
    assert len(ps) == 1
    assert ps[0].subject == "principalSet://iam.googleapis.com/locations/global/workforcePools/okta/* · roles/storage.objectViewer on projects/p1"
    assert "bypassing group-scoped baselines" in ps[0].item
    assert json.loads(ps[0].raw or "{}")["member"].endswith("/*")


def test_catalog_and_demo_data_world_include_265_codes() -> None:
    for code in ("gcp_domain_wide_iam_binding", "gcp_broad_principalset_wildcard"):
        assert get_type(code) is not None
    world = DemoDataWorld(leavers=True)
    codes = {i.code for i in world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))}
    assert {"gcp_domain_wide_iam_binding", "gcp_broad_principalset_wildcard"} <= codes
