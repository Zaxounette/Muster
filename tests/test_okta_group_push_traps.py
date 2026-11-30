"""Tests for Okta group push, APP_GROUP, and group priority traps (#216)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import yaml

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.okta.client import OktaConnector
from muster.connectors.okta.config_checks import (
    OKTA_FINDING_TYPES,
    app_group_priority_conflict_issues,
    baseline_group_app_mastered_issues,
    push_and_assign_conflict_issues,
)
from muster.connectors.plugin import ConfigAuditContext


def _okta(routes: dict[str, Any]) -> OktaConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in routes:
            val = routes[path]
            if callable(val):
                return val(request)
            if isinstance(val, int):
                return httpx.Response(val, json={"errorSummary": "refused"})
            return httpx.Response(200, json=val)
        return httpx.Response(200, json=[])

    return OktaConnector(
        "https://acme.okta.test",
        "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_okta_types_catalog_includes_new_traps():
    raw = (Path(__file__).resolve().parents[1] / "src/muster/connectors/okta_types.yaml").read_text(encoding="utf-8")
    catalog = yaml.safe_load(raw)["types"]
    for code in ("group_push_and_assign_conflict", "baseline_group_app_mastered", "app_group_priority_conflict"):
        assert code in OKTA_FINDING_TYPES
        entry = catalog[code]
        assert len(entry["short"]) <= 40
        assert entry["severity"] in ("low", "medium", "high", "critical")
        assert entry["fix"]


def test_detects_all_three_group_traps_via_okta_connector():
    okta = _okta({
        "/api/v1/users": [
            {"id": "u1", "status": "ACTIVE", "profile": {"email": "nora@acme.test", "firstName": "Nora", "lastName": "Becker"}},
            {"id": "u2", "status": "DEPROVISIONED", "profile": {"email": "gus@acme.test", "firstName": "Gus", "lastName": "Lima"}},
        ],
        "/api/v1/groups": [
            {"id": "g-push", "type": "OKTA_GROUP", "profile": {"name": "sales-emea"}},
            {"id": "g-app", "type": "APP_GROUP", "profile": {"name": "contractors"}},
            {"id": "g-eng", "type": "OKTA_GROUP", "profile": {"name": "eng-platform"}},
        ],
        "/api/v1/apps": [
            {"id": "0oa-gws", "name": "google", "label": "Google Workspace", "status": "ACTIVE"},
        ],
        "/api/v1/apps/0oa-gws/groups": [
            {"id": "g-push", "priority": 1, "profile": {"orgUnitPath": "/Sales"}},
            {"id": "g-eng", "priority": 2, "profile": {"orgUnitPath": "/Engineering"}},
        ],
        "/api/v1/apps/0oa-gws/group-push/mappings": [
            {"id": "m1", "sourceGroupId": "g-push", "status": "ACTIVE"},
        ],
        "/api/v1/groups/g-push/users": [{"id": "u1"}, {"id": "u2"}],
        "/api/v1/groups/g-eng/users": [{"id": "u1"}, {"id": "u2"}],
    })

    issues = okta.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset({"contractors", "sales-emea"})))
    by_code = {i.code: i for i in issues}

    assert "baseline_group_app_mastered" in by_code
    assert by_code["baseline_group_app_mastered"].subject == "contractors"
    assert json.loads(by_code["baseline_group_app_mastered"].raw or "{}")["type"] == "APP_GROUP"

    assert "group_push_and_assign_conflict" in by_code
    assert "sales-emea" in by_code["group_push_and_assign_conflict"].subject

    assert "app_group_priority_conflict" in by_code
    assert "nora@acme.test" in by_code["app_group_priority_conflict"].subject
    assert by_code["app_group_priority_conflict"].people == ("u1",)
    # Inactive user u2 must not trigger priority conflict.
    assert not any(i.code == "app_group_priority_conflict" and "u2" in i.people for i in issues)


def test_graceful_config_not_read_on_refused_groups_or_apps():
    okta = _okta({
        "/api/v1/groups": 403,
        "/api/v1/apps": 403,
    })
    okta.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset({"contractors"})))
    unread = okta.config_unread()
    assert any(u.what == "groups" and "HTTP 403" in u.reason for u in unread)


def test_pure_helpers_negative_cases():
    assert baseline_group_app_mastered_issues([{"id": "g1", "type": "OKTA_GROUP", "profile": {"name": "eng"}}], {"eng"}) == []
    assert push_and_assign_conflict_issues(
        "Workspace",
        [{"id": "g1"}],
        [{"sourceGroupId": "g1", "status": "INACTIVE"}],
        {"g1": "eng"},
    ) == []
    assert app_group_priority_conflict_issues(
        "Workspace",
        [
            {"id": "g1", "priority": 1, "profile": {"orgUnitPath": "/Eng"}},
            {"id": "g2", "priority": 2, "profile": {"orgUnitPath": "/Eng"}},
        ],
        {"g1": {"u1"}, "g2": {"u1"}},
        [],
        {"g1": "eng", "g2": "eng2"},
    ) == []


def test_demo_data_world_emits_group_traps():
    world = DemoDataWorld()
    issues = world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset(), grants=frozenset({("slack", "group", "contractors")})))
    codes = {i.code for i in issues}
    assert {"group_push_and_assign_conflict", "baseline_group_app_mastered", "app_group_priority_conflict"} <= codes
