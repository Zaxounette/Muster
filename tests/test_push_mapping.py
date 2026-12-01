"""M14: which Okta app pushes to each tool."""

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


def _okta(push_apps: str = "") -> OktaConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/apps":
            return httpx.Response(200, json=APPS)
        if path.startswith("/api/v1/apps/"):
            app = next((a for a in APPS if a["id"] == path.rsplit("/", 1)[-1]), None)
            return httpx.Response(200, json=app) if app else httpx.Response(404, json={})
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


def test_without_a_choice_the_test_read_says_so():
    result = _okta().test_read(TestReadContext())
    push = next(c for c in result.checks if c.capability == "push_status")
    assert "no Okta app is chosen" in push.detail


def test_a_connector_without_a_mapping_has_no_mapping_page(client):
    assert client.get("/api/v1/connectors/demo_data/mapping").status_code == 404
    okta = client.get("/api/v1/connectors/okta").json()
    assert okta["mapping"]["setting"] == "okta_push_apps"


def test_the_mapping_page_lists_pushed_tools_even_when_okta_cannot_be_read(client):
    body = client.get("/api/v1/connectors/okta/mapping").json()
    apps = [t["app"] for t in body["tools"]]
    assert "workspace" in apps and "okta" not in apps
    assert body["error"]  # no Okta credentials in tests: the tools still show
