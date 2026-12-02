"""Automatic Okta Group Push app discovery and env-override tests."""

from __future__ import annotations

import httpx

from muster.connectors.okta import OktaConnector, push_choices
from muster.connectors.plugin import TestReadContext

ORG = "https://acme.okta.com"
APPS = [
    {"id": "0oa-google", "name": "google", "label": "Google Workspace", "status": "ACTIVE", "features": ["GROUP_PUSH"]},
    {"id": "0oa-slack", "name": "slack", "label": "Slack", "status": "ACTIVE", "features": []},
    {"id": "0oa-other", "name": "bookmark", "label": "Wiki", "status": "ACTIVE"},
]


def _okta(push_apps: str = "", *, apps: list[dict] | None = None, logs_status: int = 200, logs: list[dict] | None = None) -> OktaConnector:
    app_list = APPS if apps is None else apps

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/apps":
            return httpx.Response(200, json=app_list)
        if path.startswith("/api/v1/apps/"):
            app = next((a for a in app_list if a["id"] == path.rsplit("/", 1)[-1]), None)
            return httpx.Response(200, json=app) if app else httpx.Response(404, json={})
        if path == "/api/v1/logs":
            if logs_status != 200:
                return httpx.Response(logs_status, json={"errorSummary": "forbidden"})
            if "application.provision.group_push" in (request.url.params.get("filter") or ""):
                return httpx.Response(200, json=logs or [])
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

    return OktaConnector(ORG, "t", push_apps=push_apps, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_choices_list_group_push_apps_first_and_propose_by_name():
    found = push_choices(_okta(), ["gcp", "slack", "workspace", "github"])
    assert [o["id"] for o in found["options"]][0] == "0oa-google"
    assert found["options"][0]["hint"] == "Group Push on"
    assert found["proposed"] == {"gcp": "0oa-google", "slack": "0oa-slack", "workspace": "0oa-google"}


def test_the_test_read_reads_each_chosen_app():
    result = _okta("workspace=0oa-google,slack=0oa-slack,github=0oa-gone").test_read(TestReadContext())
    push = next(c for c in result.checks if c.capability == "push_status")
    assert "workspace: 'Google Workspace' active" in push.detail
    assert "slack: 'Slack' active, Group Push is off" in push.detail
    assert "github: app 0oa-gone not found" in push.detail


def test_test_read_auto_discovers_push_apps_and_skips_when_none_exist():
    result = _okta().test_read(TestReadContext())
    push = next(c for c in result.checks if c.capability == "push_status")
    assert "workspace: 'Google Workspace' active" in push.detail
    assert "slack: 'Slack' active, Group Push is off" in push.detail

    empty_result = _okta(apps=[]).test_read(TestReadContext())
    empty_push = next(c for c in empty_result.checks if c.capability == "push_status")
    assert empty_push.state == "skipped"
    assert "no Okta Group Push app discovered" in empty_push.detail


def test_push_app_ids_prioritizes_group_push_and_discovers_from_system_log():
    # Priority: GROUP_PUSH feature first, even when a non-GROUP_PUSH app appears earlier.
    apps = [
        {"id": "0oa-slack-nopush", "name": "slack", "label": "Slack SAML", "status": "ACTIVE", "features": []},
        {"id": "0oa-slack-push", "name": "slack", "label": "Slack Push", "status": "ACTIVE", "features": ["GROUP_PUSH"]},
    ]
    log_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal log_calls
        path = request.url.path
        if path == "/api/v1/apps":
            return httpx.Response(200, json=apps)
        if path == "/api/v1/logs":
            log_calls += 1
            return httpx.Response(200, json=[
                {
                    "eventType": "application.provision.group_push.create",
                    "target": [
                        {"type": "AppInstance", "id": "0oa-custom-ws", "alternateId": "Google Workspace Custom", "displayName": "Custom Workspace"},
                        {"type": "AppInstance", "id": "0oa-slack-push", "alternateId": "Slack", "displayName": "Slack Push"},
                    ],
                },
            ])
        return httpx.Response(200, json=[])

    okta = OktaConnector(ORG, "t", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert okta._push_app_ids("slack") == ["0oa-slack-push", "0oa-slack-nopush"]
    assert okta._push_app_ids("workspace") == ["0oa-custom-ws"]
    assert okta._push_app_ids("gcp") == ["0oa-custom-ws"]
    # Cached per RULES_TTL: only 1 System Log call across multiple lookups.
    assert log_calls == 1

    # 403 on /api/v1/logs is tolerated gracefully.
    okta_403 = _okta(apps=[], logs_status=403)
    assert okta_403._push_app_ids("workspace") == []

    # Env override (MUSTER_OKTA_PUSH_APPS) takes Priority 1.
    okta_override = _okta("workspace=0oa-env-override")
    assert okta_override._push_app_ids("workspace") == ["0oa-env-override"]


def test_okta_connector_no_longer_exposes_manual_mapping_form(client):
    assert client.get("/api/v1/connectors/demo_data/mapping").status_code == 404
    okta = client.get("/api/v1/connectors/okta").json()
    assert okta["mapping"] is None
    assert client.get("/api/v1/connectors/okta/mapping").status_code == 404