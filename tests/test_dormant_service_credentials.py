"""Tests for dormant or unrotated service credentials (dormant_service_credential, #235)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from muster.config import Settings
from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


def _iso(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _okta(handler: Any, *, dormant_days: int = 90, max_age_days: int = 180) -> OktaConnector:
    return OktaConnector(
        "https://acme.okta.test",
        "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        dormant_credential_days=dormant_days,
        max_credential_age_days=max_age_days,
    )


def _okta_handler(tokens: list[dict[str, Any]] | None = None, *, refuse: bool = False):
    users = [{"id": "u-active", "status": "ACTIVE", "profile": {"email": "active@acme.test"}}]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/users":
            return httpx.Response(200, json=users)
        if path == "/api/v1/api-tokens":
            if refuse:
                return httpx.Response(403, json={"errorSummary": "Forbidden"})
            return httpx.Response(200, json=tokens or [])
        if path in (
            "/api/v1/groups",
            "/api/v1/groups/rules",
            "/api/v1/mappings",
            "/api/v1/logs",
            "/api/v1/apps",
            "/api/v1/meta/types/user",
            "/api/v1/idps",
        ):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    return handler


def test_okta_fresh_token_is_clean() -> None:
    tokens = [
        {"id": "t-fresh", "name": "Fresh Sync", "userId": "u-active", "created": _iso(30), "lastUpdated": _iso(5)},
    ]
    conn = _okta(_okta_handler(tokens))
    issues = [i for i in conn.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
              if i.code == "dormant_service_credential"]
    assert issues == []


def test_okta_dormant_and_unrotated_tokens_flagged_and_refusal_recorded() -> None:
    tokens = [
        {
            "id": "t-dormant",
            "name": "Dormant Token",
            "userId": "u-active",
            "created": _iso(120),
            "lastUpdated": _iso(100),
            "tokenValue": "secret-123",
        },
        {
            "id": "t-old",
            "name": "Unrotated Token",
            "userId": "u-active",
            "created": _iso(200),
            "lastUpdated": _iso(5),
        },
    ]
    conn = _okta(_okta_handler(tokens))
    issues = [i for i in conn.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
              if i.code == "dormant_service_credential"]
    by_name = {i.subject: i for i in issues}
    assert set(by_name) == {"Dormant Token", "Unrotated Token"}
    assert "unused" in by_name["Dormant Token"].item
    assert "secret-123" not in (by_name["Dormant Token"].raw or "")
    assert "created" in by_name["Unrotated Token"].item

    refused = _okta(_okta_handler(refuse=True))
    assert [i for i in refused.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
            if i.code == "dormant_service_credential"] == []
    assert any("dormant_service_credential" in u.codes for u in refused.config_unread())


def test_gcp_sa_key_age_system_managed_skipped_and_refusal_recorded() -> None:
    class _EmptyGroups:
        def group_members(self, group: str) -> set[str]:
            return set()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/serviceAccounts?pageSize=100"):
            return httpx.Response(200, json={"accounts": [{"email": "ci@p1.iam.gserviceaccount.com"}]})
        if "/keys" in url:
            return httpx.Response(200, json={"keys": [
                {
                    "name": "projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys/k-fresh",
                    "keyType": "USER_MANAGED",
                    "validAfterTime": _iso(30),
                },
                {
                    "name": "projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys/k-sys",
                    "keyType": "SYSTEM_MANAGED",
                    "validAfterTime": _iso(400),
                },
                {
                    "name": "projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys/k-old",
                    "keyType": "USER_MANAGED",
                    "validAfterTime": _iso(240),
                },
            ]})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, _EmptyGroups())
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        scopes=frozenset({"projects/p1"}),
        active_emails=frozenset({"active@acme.test"}),
    )
    issues = [i for i in plugin.config_issues(ctx) if i.code == "dormant_service_credential"]
    assert len(issues) == 1
    assert "k-old" in issues[0].subject
    assert "240d" in issues[0].item
    assert json.loads(issues[0].raw or "{}")["project"] == "p1"

    def refused_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/serviceAccounts?pageSize=100"):
            return httpx.Response(200, json={"accounts": [{"email": "ci@p1.iam.gserviceaccount.com"}]})
        if "/keys" in str(request.url):
            return httpx.Response(403, json={"error": {"message": "Permission denied"}})
        return httpx.Response(404, json={})

    refused_plugin = GcpPlugin(
        GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(refused_handler))),
        _EmptyGroups(),
    )
    assert [i for i in refused_plugin.config_issues(ctx) if i.code == "dormant_service_credential"] == []
    assert any("dormant_service_credential" in u.codes for u in refused_plugin.config_unread())


def test_settings_defaults_and_demo_data_world_catalog() -> None:
    s = Settings()
    assert s.service_credential_dormant_days == 90
    assert s.service_credential_max_age_days == 180
    ft = get_type("dormant_service_credential")
    assert ft is not None
    world = DemoDataWorld(leavers=True)
    assert "dormant_service_credential" in {
        i.code for i in world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    }
