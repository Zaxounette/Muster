from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


def _ctx(*, scopes: tuple[str, ...] = (), grants: tuple[tuple[str, str, str], ...] = ()) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(grants),
        scopes=frozenset(scopes),
    )


def test_249_wif_unrestricted_provider_flags_empty_skips_conditioned_and_disabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={"results": []})
        if path == "/v1/locations/global/workforcePools":
            return httpx.Response(200, json={"workforcePools": [
                {"name": "locations/global/workforcePools/okta-wf", "state": "ACTIVE"},
            ]})
        if path == "/v1/locations/global/workforcePools/okta-wf/providers":
            return httpx.Response(200, json={"workforcePoolProviders": [
                {
                    "name": "locations/global/workforcePools/okta-wf/providers/unrestricted",
                    "state": "ACTIVE",
                    "attributeCondition": "",
                },
                {
                    "name": "locations/global/workforcePools/okta-wf/providers/conditioned",
                    "state": "ACTIVE",
                    "attributeCondition": "assertion.sub.startsWith('eng-')",
                },
                {
                    "name": "locations/global/workforcePools/okta-wf/providers/disabled",
                    "state": "ACTIVE",
                    "disabled": True,
                },
                {
                    "name": "locations/global/workforcePools/okta-wf/providers/deleted",
                    "state": "DELETED",
                },
            ]})
        if path == "/v1/projects/prod-app/locations/global/workloadIdentityPools":
            return httpx.Response(200, json={"workloadIdentityPools": [
                {"name": "projects/prod-app/locations/global/workloadIdentityPools/gh-actions", "state": "ACTIVE"},
            ]})
        if path == "/v1/projects/prod-app/locations/global/workloadIdentityPools/gh-actions/providers":
            return httpx.Response(200, json={"workloadIdentityPoolProviders": [
                {
                    "name": "projects/prod-app/locations/global/workloadIdentityPools/gh-actions/providers/oidc",
                    "state": "ACTIVE",
                    "attributeCondition": "   ",
                },
            ]})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="111", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx(scopes=("projects/prod-app",))) if i.code == "gcp_wif_unrestricted_provider"]
    assert len(issues) == 2
    assert "okta-wf" in issues[0].subject
    assert "empty attributeCondition" in (issues[0].item or "")
    assert "Muster cannot prove this federated GCP role is limited to baseline users" in (issues[0].item or "")
    assert json.loads(issues[0].raw or "{}")["attributeCondition"] == ""
    assert "gh-actions" in issues[1].subject
    assert get_type("gcp_wif_unrestricted_provider").short == "Empty WIF attributeCondition"


def test_249_wif_refused_read_reports_config_unread() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={"results": []})
        if "workforcePools" in path or "workloadIdentityPools" in path:
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="111", asset_connector=gcp)  # type: ignore[arg-type]
    assert plugin.config_issues(_ctx(scopes=("projects/prod-app",))) == []
    unread = plugin.config_unread()
    assert any("gcp_wif_unrestricted_provider" in u.codes for u in unread)


def test_249_demo_data_world_emits_gcp_wif_unrestricted_provider() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    assert "gcp_wif_unrestricted_provider" in {i.code for i in issues}
