"""S9: GCP keys that people who left made (2026-11-16; v0.66.0)."""

from __future__ import annotations

import httpx

from muster.connectors.gcp import GcpConnector, GcpPlugin, key_issues
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type

ACTIVE = frozenset({"ana@acme.test"})
SA_KEY = "projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys/k-left"


def test_key_rows_name_the_maker_who_left():
    sa_keys = [
        {"name": SA_KEY, "serviceAccount": "ci@p1.iam.gserviceaccount.com"},
        {"name": "projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys/k-here",
         "serviceAccount": "ci@p1.iam.gserviceaccount.com"},
        {"name": "projects/p1/serviceAccounts/x@p1.iam.gserviceaccount.com/keys/k-robot",
         "serviceAccount": "x@p1.iam.gserviceaccount.com"},
        {"name": "projects/p1/serviceAccounts/x@p1.iam.gserviceaccount.com/keys/k-old",
         "serviceAccount": "x@p1.iam.gserviceaccount.com"},  # older than the log: no maker, no row
    ]
    api_keys = [{"name": "projects/123/locations/global/keys/u-1", "uid": "u-1", "displayName": "maps",
                 "keyString": "never-stored"}]
    creators = {"k-left": "bo@acme.test", "k-here": "ana@acme.test",
                "k-robot": "deployer@p1.iam.gserviceaccount.com", "u-1": "bo@acme.test"}
    issues = key_issues("p1", sa_keys, api_keys, creators, ACTIVE)
    assert [(i.code, i.subject) for i in issues] == [
        ("sa_key_creator_left", "key ci@p1.iam.gserviceaccount.com · k-left"),
        ("api_key_creator_left", "API key maps"),
    ]
    assert issues[0].item == "in p1; made by bo@acme.test, who is not an active person"
    assert all(i.app == "gcp" and i.severity is None for i in issues)
    assert "never-stored" not in (issues[1].raw or "")  # the key string is never kept
    assert get_type("sa_key_creator_left").severity == "high"
    assert get_type("api_key_creator_left").severity == "medium"


def _plugin(handler) -> GcpPlugin:
    connector = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return GcpPlugin(connector, groups=None, expansion=None)  # type: ignore[arg-type]


def test_the_plugin_reads_keys_and_the_audit_log_read_only():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append(f"{request.method} {request.url.host}{path}")
        if path == "/v2/entries:list":
            assert request.method == "POST"  # a read: Logging's list call is a POST
            return httpx.Response(200, json={"entries": [{"protoPayload": {
                "methodName": "google.iam.admin.v1.CreateServiceAccountKey",
                "authenticationInfo": {"principalEmail": "Bo@acme.test"},
                "response": {"name": SA_KEY}}}]})
        if path.endswith(":getIamPolicy"):
            assert request.method == "POST"
            return httpx.Response(404, json={})
        assert request.method == "GET"
        if path == "/v1/projects/p1/serviceAccounts":
            return httpx.Response(200, json={"accounts": [{"email": "ci@p1.iam.gserviceaccount.com"}]})
        if path == "/v1/projects/p1/serviceAccounts/ci@p1.iam.gserviceaccount.com/keys":
            assert request.url.params.get("keyTypes") == "USER_MANAGED"
            return httpx.Response(200, json={"keys": [{"name": SA_KEY}, {"name": SA_KEY + "-off", "disabled": True}]})
        if path == "/v2/projects/p1/locations/global/keys":
            return httpx.Response(403, json={"error": {"code": 403}})  # no API keys role: skip that read
        return httpx.Response(404, json={})

    context = ConfigAuditContext(attributes=frozenset(), groups=frozenset(),
                                 scopes=frozenset({"projects/p1", "folders/9"}), active_emails=ACTIVE)
    issues = _plugin(handler).config_issues(context)
    assert [(i.code, i.subject) for i in issues] == [("sa_key_creator_left", "key ci@p1.iam.gserviceaccount.com · k-left")]
    assert not any("folders" in s for s in seen)  # projects only
    # Without the active people (no IdP read), nothing is read and nothing is said.
    seen.clear()
    assert _plugin(handler).config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset(),
                                                             scopes=frozenset({"projects/p1"}))) == []
    assert seen == []
