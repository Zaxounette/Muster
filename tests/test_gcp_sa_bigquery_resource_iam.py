"""Tests for GCP service account resource-level IAM and BigQuery dataset ACLs (#259)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


class _Groups:
    def __init__(self, members: dict[str, set[str]] | None = None) -> None:
        self._members = members or {}

    def group_members(self, group: str) -> set[str]:
        return set(self._members.get(group, set()))


class _Expansion:
    def __init__(self, members: dict[str, set[str]]) -> None:
        self._members = members

    def expand_members(self, group: str) -> set[str]:
        return set(self._members.get(group, set()))


def test_sa_resource_iam_direct_and_group_expansion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/projects/p1/serviceAccounts":
            return httpx.Response(200, json={"accounts": [{"email": "ci@p1.iam.gserviceaccount.com"}]})
        if path == "/v1/projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com:getIamPolicy":
            return httpx.Response(200, json={"bindings": [
                {
                    "role": "roles/iam.serviceAccountTokenCreator",
                    "members": ["user:leaver@acme.test", "group:ops@acme.test"],
                },
                {
                    "role": "roles/iam.serviceAccountUser",
                    "members": ["user:alice@acme.test"],
                },
            ]})
        return httpx.Response(404, json={})

    conn = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    expansion = _Expansion({"ops@acme.test": {"alice@acme.test", "gone@acme.test"}})
    plugin = GcpPlugin(conn, _Groups(), expansion=expansion)
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        scopes=frozenset({"projects/p1"}),
        active_emails=frozenset({"alice@acme.test"}),
    )
    issues = [i for i in plugin.config_issues(ctx) if i.code == "gcp_sa_resource_iam_risk"]
    assert len(issues) == 3
    by_sub = {i.subject: i for i in issues}
    assert "user:leaver@acme.test · ci@p1.iam.gserviceaccount.com" in by_sub
    assert "user:alice@acme.test · ci@p1.iam.gserviceaccount.com" in by_sub
    group_issue = by_sub["gone@acme.test via ops@acme.test · ci@p1.iam.gserviceaccount.com"]
    assert "ci@p1.iam.gserviceaccount.com -> ops@acme.test -> gone@acme.test" in group_issue.item
    assert json.loads(group_issue.raw or "{}")["path"] == "ci@p1.iam.gserviceaccount.com -> ops@acme.test -> gone@acme.test"


def test_bigquery_dataset_acl_direct_group_special_and_403() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/bigquery/v2/projects/p1/datasets":
            return httpx.Response(200, json={"datasets": [{"datasetReference": {"datasetId": "analytics"}}]})
        if path == "/bigquery/v2/projects/p1/datasets/analytics":
            return httpx.Response(200, json={"access": [
                {"role": "READER", "specialGroup": "allAuthenticatedUsers"},
                {"role": "WRITER", "userByEmail": "ext@partner.test"},
                {"role": "READER", "groupByEmail": "analysts@acme.test"},
            ]})
        return httpx.Response(404, json={})

    conn = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    groups = _Groups({"analysts@acme.test": {"alice@acme.test", "former@acme.test"}})
    plugin = GcpPlugin(conn, groups)
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        scopes=frozenset({"projects/p1"}),
        active_emails=frozenset({"alice@acme.test"}),
    )
    issues = [i for i in plugin.config_issues(ctx) if i.code == "gcp_bigquery_dataset_iam_risk"]
    by_sub = {i.subject: i for i in issues}
    assert set(by_sub) == {
        "allAuthenticatedUsers · p1.analytics",
        "user:ext@partner.test · p1.analytics",
        "former@acme.test via analysts@acme.test · p1.analytics",
    }
    assert "p1.analytics -> analysts@acme.test -> former@acme.test" in by_sub["former@acme.test via analysts@acme.test · p1.analytics"].item

    def refused_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bigquery/v2/projects/p1/datasets":
            return httpx.Response(403, json={"error": {"message": "Permission denied"}})
        return httpx.Response(404, json={})

    refused_plugin = GcpPlugin(
        GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(refused_handler))),
        _Groups(),
    )
    assert [i for i in refused_plugin.config_issues(ctx) if i.code == "gcp_bigquery_dataset_iam_risk"] == []
    assert any("gcp_bigquery_dataset_iam_risk" in u.codes for u in refused_plugin.config_unread())


def test_catalog_and_demo_data_world_include_259_codes() -> None:
    for code in ("gcp_sa_resource_iam_risk", "gcp_bigquery_dataset_iam_risk"):
        assert get_type(code) is not None
    world = DemoDataWorld(leavers=True)
    codes = {i.code for i in world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))}
    assert {"gcp_sa_resource_iam_risk", "gcp_bigquery_dataset_iam_risk"} <= codes
