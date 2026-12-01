"""Tests for Workspace OU mismatch, license presence/reclamation, and hidden GAL (#218)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace import LICENSING_SCOPE, WorkspaceConnector
from muster.specdiff import parse_yaml


def _ws(
    *,
    users: list[dict[str, object]],
    groups: dict[str, list[dict[str, object]]] | None = None,
    license_items: list[dict[str, object]] | None = None,
    license_status: int = 200,
    licensing_enabled: bool = True,
) -> WorkspaceConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/admin/directory/v1/users"):
            return httpx.Response(200, json={"users": users})
        if "/admin/directory/v1/groups/" in path and path.endswith("/members"):
            key = path.split("/groups/")[1].split("/members")[0]
            return httpx.Response(200, json={"members": (groups or {}).get(key, [])})
        if path.endswith("/licenseAssignments"):
            return httpx.Response(license_status, json={"items": license_items or []})
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(
        token=lambda: "dir-token",
        domain="acme.test",
        client=client,
        licensing_token=(lambda: "lic-token") if licensing_enabled else None,
    )


def test_expected_ou_parsed_in_spec_and_flagged_on_mismatch():
    spec = parse_yaml("""
tenant: acme
baselines:
  - id: eng
    when: department == "Engineering"
    grant:
      - app: workspace
        group: eng
        expected_ou: /Engineering
""")
    assert spec.baselines[0].grants[0].expected_ou == "/Engineering"

    conn = _ws(
        users=[
            {"id": "1", "primaryEmail": "ana@acme.test", "suspended": False, "orgUnitPath": "/Engineering"},
            {"id": "2", "primaryEmail": "bob@acme.test", "suspended": False, "orgUnitPath": "/Contractors"},
        ],
        groups={
            "eng@acme.test": [
                {"email": "ana@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "bob@acme.test", "type": "USER", "role": "MEMBER"},
            ],
        },
        licensing_enabled=False,
    )
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng"}),
        grants=frozenset({("workspace", "auto", "eng")}),
        expected_ous=frozenset({("eng", "/Engineering")}),
        active_emails=frozenset({"ana@acme.test", "bob@acme.test"}),
    )
    issues = conn.config_issues(ctx)
    assert [(i.code, i.subject) for i in issues] == [("workspace_ou_mismatch", "bob@acme.test")]
    raw = json.loads(issues[0].raw or "{}")
    assert raw["expected_ou"] == "/Engineering"


def test_license_missing_suspended_holds_license_and_hidden_gal():
    conn = _ws(
        users=[
            {"id": "1", "primaryEmail": "licensed@acme.test", "suspended": False, "includeInGlobalAddressList": True},
            {"id": "2", "primaryEmail": "unlicensed@acme.test", "suspended": False, "includeInGlobalAddressList": True},
            {"id": "3", "primaryEmail": "susp@acme.test", "suspended": True, "includeInGlobalAddressList": True},
            {"id": "4", "primaryEmail": "ghost@acme.test", "suspended": False, "includeInGlobalAddressList": False},
        ],
        groups={
            "eng@acme.test": [
                {"email": "licensed@acme.test", "type": "USER", "role": "MEMBER"},
                {"email": "unlicensed@acme.test", "type": "USER", "role": "MEMBER"},
            ],
        },
        license_items=[
            {"userId": "licensed@acme.test", "skuId": "1010020020", "skuName": "Google Workspace Enterprise"},
            {"userId": "susp@acme.test", "skuId": "1010020020", "skuName": "Google Workspace Enterprise"},
        ],
    )
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng"}),
        grants=frozenset({("workspace", "auto", "eng")}),
        active_emails=frozenset({"licensed@acme.test", "unlicensed@acme.test"}),
    )
    issues = conn.config_issues(ctx)
    by_code = {(i.code, i.subject): i for i in issues}
    assert ("workspace_license_missing", "unlicensed@acme.test") in by_code
    assert ("suspended_holds_license", "susp@acme.test") in by_code
    assert ("hidden_gal_unmanaged", "ghost@acme.test") in by_code
    assert ("workspace_license_missing", "licensed@acme.test") not in by_code


def test_missing_licensing_scope_reports_coverage_gap_without_false_findings():
    conn = _ws(
        users=[{"id": "1", "primaryEmail": "ana@acme.test", "suspended": False}],
        groups={"eng@acme.test": [{"email": "ana@acme.test", "type": "USER", "role": "MEMBER"}]},
        license_status=403,
    )
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng"}),
        grants=frozenset({("workspace", "auto", "eng")}),
        active_emails=frozenset({"ana@acme.test"}),
    )
    issues = conn.config_issues(ctx)
    assert [i for i in issues if i.code in ("workspace_license_missing", "suspended_holds_license")] == []
    unread = conn.config_unread()
    assert len(unread) == 1 and LICENSING_SCOPE in str(unread[0])


def test_demo_data_world_emits_218_codes_when_leavers_enabled():
    world = DemoDataWorld(leavers=True)
    issues = world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    codes = {i.code for i in issues}
    assert {"workspace_ou_mismatch", "workspace_license_missing", "suspended_holds_license", "hidden_gal_unmanaged"} <= codes
