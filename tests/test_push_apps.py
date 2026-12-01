"""D6: a push app for each app, and Okta's real Group Push filter and statuses."""

from __future__ import annotations

import httpx

from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import push_mapping_of

APPS = [{"id": "0oa-google", "name": "google", "label": "Google Workspace"},
        {"id": "0oa-slack", "name": "slack", "label": "Slack"},
        {"id": "0oa-wiki", "name": "acme_saml", "label": "Wiki"}]
MAPPINGS = {
    "0oa-google": [{"id": "m1", "sourceGroupId": "g-eng", "status": "ACTIVE", "lastPush": "2026-11-16T08:00:00Z"},
                   {"id": "m2", "sourceGroupId": "g-sales", "status": "ERROR", "errorSummary": "Group name exists"}],
    "0oa-slack": [{"id": "m3", "sourceGroupId": "g-eng", "status": "INACTIVE"}],
}


def _okta(push_apps: str = "", push_app_id: str = "") -> tuple[OktaConnector, list[str]]:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        path = request.url.path
        calls.append(path)
        if path == "/api/v1/groups":
            name = str(request.url.params.get("search"))
            assert name.startswith("profile.name eq ")  # Okta refuses "name eq" (live, 2026-11-17)
            return httpx.Response(200, json=[{"id": f"g-{n}"} for n in ("eng", "sales") if f'"{n}"' in name])
        if path == "/api/v1/apps":
            return httpx.Response(200, json=APPS)
        if path.endswith("/group-push/mappings"):
            app_id = path.split("/")[4]
            if app_id not in MAPPINGS:
                return httpx.Response(404, json={"errorCode": "E0000007"})
            # Okta filters by sourceGroupId; an unknown parameter would be ignored.
            source = request.url.params.get("sourceGroupId")
            assert source and "groupId" not in request.url.params
            return httpx.Response(200, json=[m for m in MAPPINGS[app_id] if m["sourceGroupId"] == source])
        return httpx.Response(404, json={})

    okta = OktaConnector("https://acme.okta.test", "token", push_app_id, push_apps,
                         client=httpx.Client(transport=httpx.MockTransport(handler)))
    return okta, calls


def test_each_app_uses_its_own_okta_push_app():
    okta, calls = _okta()
    assert okta.push_mapping("eng", "workspace").status == "ok"  # the google app: ACTIVE
    slack = okta.push_mapping("eng", "slack")
    assert slack.status == "drift" and "Okta does not push this group" in slack.detail  # INACTIVE
    sales = okta.push_mapping("sales", "workspace")
    assert sales.status == "drift" and sales.detail.endswith("Group name exists")  # ERROR with its summary
    # M14: the GCP group path reads a Google group, so Okta's Google app pushes it.
    assert okta.push_mapping("eng", "gcp").status == "ok"
    # An app without a known Okta push app, and no fallback: nothing to check.
    assert okta.push_mapping("eng", "github").detail == "no group push mapping configured"
    assert calls.count("/api/v1/apps") == 1  # the app list is read once a minute


def test_the_setting_wins_and_the_old_single_app_is_the_fallback():
    okta, calls = _okta(push_apps="slack=0oa-google")
    assert okta.push_mapping("eng", "slack").status == "ok"  # the setting names the google app
    assert "/api/v1/apps" not in calls
    okta, _ = _okta(push_app_id="0oa-slack")
    assert okta.push_mapping("eng", None).status == "drift"  # no app given: okta_push_app_id, as before
    okta, _ = _okta(push_app_id="0oa-wiki")
    assert okta.push_mapping("eng", "github").detail == "no mapping for this group"  # that app does not push


def test_an_older_directory_takes_the_group_only():
    assert push_mapping_of(lambda group: f"old:{group}", "eng", "slack") == "old:eng"
