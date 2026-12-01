"""Tests for Okta inbound Identity Provider auditing (unknown_inbound_idp, #234)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


def _ctx() -> ConfigAuditContext:
    return ConfigAuditContext(attributes=frozenset(), groups=frozenset())


def _okta(handler: Any) -> OktaConnector:
    return OktaConnector(
        "https://acme.okta.test",
        "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _base_handler(idps_response: httpx.Response):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/idps":
            return idps_response
        if path in (
            "/api/v1/users",
            "/api/v1/groups",
            "/api/v1/groups/rules",
            "/api/v1/mappings",
            "/api/v1/logs",
            "/api/v1/apps",
            "/api/v1/meta/types/user",
            "/api/v1/api-tokens",
        ):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    return handler


def test_no_inbound_idps_is_clean() -> None:
    conn = _okta(_base_handler(httpx.Response(200, json=[])))
    issues = [i for i in conn.config_issues(_ctx()) if i.code == "unknown_inbound_idp"]
    assert issues == []
    assert conn.config_unread() == []


def test_active_inbound_idp_flagged_and_inactive_skipped() -> None:
    payload = [
        {"id": "0oa-active", "name": "External SAML IdP", "type": "SAML2", "status": "ACTIVE"},
        {"id": "0oa-inactive", "name": "Old OIDC IdP", "type": "OIDC", "status": "INACTIVE"},
    ]
    conn = _okta(_base_handler(httpx.Response(200, json=payload)))
    issues = [i for i in conn.config_issues(_ctx()) if i.code == "unknown_inbound_idp"]
    assert len(issues) == 1
    assert issues[0].subject == "External SAML IdP"
    assert "SAML2" in issues[0].item
    assert issues[0].raw is not None
    assert json.loads(issues[0].raw)["id"] == "0oa-active"


def test_refused_idp_read_reports_config_unread() -> None:
    conn = _okta(_base_handler(httpx.Response(403, json={"errorSummary": "Forbidden"})))
    issues = [i for i in conn.config_issues(_ctx()) if i.code == "unknown_inbound_idp"]
    assert issues == []
    unread = conn.config_unread()
    assert any("unknown_inbound_idp" in u.codes for u in unread)


def test_demo_data_world_and_catalog_include_unknown_inbound_idp() -> None:
    ft = get_type("unknown_inbound_idp")
    assert ft is not None
    assert ft.step == "idp_profile"
    world = DemoDataWorld(leavers=True)
    codes = {i.code for i in world.config_issues(_ctx())}
    assert "unknown_inbound_idp" in codes
