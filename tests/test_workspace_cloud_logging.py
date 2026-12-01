"""Workspace admin changes from Cloud Logging, no user account (v0.80.0)."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import httpx

from muster.connectors import workspace
from muster.connectors.plugin import TestReadContext
from muster.connectors.workspace import LOGGING_SCOPE, WorkspaceConnector, log_activity

# The shape Cloud Logging returned in the live tenant (values shortened).
ENTRY = {
    "logName": "organizations/9/logs/cloudaudit.googleapis.com%2Factivity",
    "timestamp": "2026-11-17T08:50:04.795629Z",
    "protoPayload": {
        "authenticationInfo": {"principalEmail": "admin@acme.test"},
        "serviceName": "admin.googleapis.com",
        "methodName": "google.admin.AdminService.addGroupMember",
        "metadata": {
            "event": [{"eventName": "ADD_GROUP_MEMBER", "eventType": "GROUP_SETTINGS", "parameter": [
                {"name": "USER_EMAIL", "value": "mo@acme.test"},
                {"name": "GROUP_EMAIL", "value": "sales-emea@acme.test"}]}],
            "activityId": {"uniqQualifier": "-7515137349947514286", "timeUsec": "1794905404795629"},
        },
    },
}


def _connector(pages, seen=None, organization="9"):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        if seen is not None:
            seen.append((request.method, request.url.host, request.url.path, body))
        if request.url.host == "logging.googleapis.com":
            answer = pages.pop(0)
            return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)
        return httpx.Response(200, json={"users": [], "members": []})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(lambda: "t", "acme.test", client=client, reports_token=lambda: "r",
                              logging_token=lambda: "l", audit_organization=organization, logging_client=client)


def test_an_entry_becomes_the_same_event_as_the_reports_api():
    activity = log_activity(ENTRY)
    assert activity["id"]["uniqueQualifier"] == "-7515137349947514286"  # the Reports id, checked live
    assert activity["actor"]["email"] == "admin@acme.test"
    assert activity["events"][0]["name"] == "ADD_GROUP_MEMBER"


def test_changes_are_read_from_the_organization_log_page_by_page():
    seen: list = []
    connector = _connector([{"entries": [ENTRY], "nextPageToken": "p2"}, {"entries": []}], seen)
    events = connector.changes(datetime(2026, 11, 17, 8), datetime(2026, 11, 17, 9))
    assert [(e.action, e.groups, e.people, e.actor, e.external_id) for e in events] == [
        ("ADD_GROUP_MEMBER", ("sales-emea@acme.test",), ("mo@acme.test",), "admin@acme.test",
         "-7515137349947514286:0")]
    assert '"principalEmail"' in (events[0].raw or "")  # the evidence is the log entry itself
    calls = [s for s in seen if s[1] == "logging.googleapis.com"]
    assert len(calls) == 2 and calls[1][3]["pageToken"] == "p2"
    method, _, path, body = calls[0]
    assert (method, path) == ("POST", "/v2/entries:list")
    assert body["resourceNames"] == ["organizations/9"]
    assert body["filter"] == ('protoPayload.serviceName="admin.googleapis.com" AND '
                              'timestamp>="2026-11-17T08:00:00Z" AND timestamp<"2026-11-17T09:00:00Z"')
    assert not any(s[1] == "admin.googleapis.com" and "reports" in s[2] for s in seen)


def test_the_test_read_says_what_is_missing():
    def check(pages, organization="9"):
        connector = _connector(pages, organization=organization)
        return [c for c in connector.test_read(TestReadContext()).checks if c.capability == "changes"][0]
    ok = check([{"entries": [ENTRY]}])
    assert ok.state == "ok" and ok.name == "Read admin changes (Cloud Logging)"
    quiet = check([{}])
    assert quiet.state == "ok" and "Google Cloud sharing" in quiet.detail
    denied = check([httpx.Response(403, json={})])
    assert denied.state == "unavailable" and "roles/logging.viewer on organizations/9" in denied.detail


def test_without_an_organization_the_reports_api_is_used_and_says_how_to_switch():
    def handler(request: httpx.Request) -> httpx.Response:
        if "reports" in request.url.path:
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"users": [], "members": []})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = WorkspaceConnector(lambda: "t", "acme.test", client=client, reports_token=lambda: "r")
    check = [c for c in connector.test_read(TestReadContext()).checks if c.capability == "changes"][0]
    assert check.state == "unavailable" and "organization id" in check.detail


def test_the_logging_token_is_asked_for_only_with_an_organization(monkeypatch):
    asked: list = []
    monkeypatch.setattr(workspace, "google_token", lambda settings, scopes=None: asked.append(scopes) or (lambda: "t"))
    base = dict(google_workspace_domain="acme.test", google_group_settings=False)
    workspace._build(SimpleNamespace(**base, google_organization="organizations/9"), {})
    assert [LOGGING_SCOPE] in asked
    asked.clear()
    workspace._build(SimpleNamespace(**base, google_organization=""), {})
    assert [LOGGING_SCOPE] not in asked
