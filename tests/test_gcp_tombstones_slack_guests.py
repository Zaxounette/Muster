from __future__ import annotations

import json
import time

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.finding_types import get as get_type


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_239_gcp_deleted_iam_tombstone_flags_user_and_service_account() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organizations/111:searchAllIamPolicies":
            return httpx.Response(200, json={
                "results": [{
                    "resource": "//cloudresourcemanager.googleapis.com/projects/prod-app",
                    "policy": {"bindings": [{
                        "role": "roles/editor",
                        "members": [
                            "deleted:user:alice@acme.test?uid=123",
                            "deleted:serviceAccount:old-sa@prod-app.iam.gserviceaccount.com?uid=456",
                            "group:eng@acme.test",
                        ],
                    }]},
                }],
            })
        if path == "/v1/roles/editor":
            return httpx.Response(200, json={"includedPermissions": []})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="111", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx()) if i.code == "gcp_deleted_iam_tombstone"]
    assert len(issues) == 2
    assert issues[0].subject.startswith("deleted:user:alice@acme.test?uid=123")
    assert issues[1].subject.startswith("deleted:serviceAccount:old-sa@prod-app.iam.gserviceaccount.com?uid=456")
    assert json.loads(issues[0].raw or "{}")["member"] == "deleted:user:alice@acme.test?uid=123"
    assert get_type("gcp_deleted_iam_tombstone").short == "Deleted IAM tombstone"


def test_239_slack_guest_lifecycle_issues_no_expiration_past_expiration_orphaned_sponsor() -> None:
    future_ts = int(time.time()) + 86400
    past_ts = int(time.time()) - 3600

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users.list"):
            return httpx.Response(200, json={
                "ok": True,
                "members": [
                    {"id": "U-ACTIVE", "name": "alice", "deleted": False, "profile": {"email": "alice@acme.test"}},
                    {"id": "U-LEFT", "name": "bob", "deleted": True, "profile": {"email": "bob@acme.test"}},
                    {"id": "U-IDP-LEFT", "name": "carol", "deleted": False, "profile": {"email": "carol@acme.test"}},
                    # Guest 1: no expiration, active sponsor
                    {
                        "id": "U-G1",
                        "name": "g1",
                        "deleted": False,
                        "is_restricted": True,
                        "profile": {"email": "g1@partner.test", "guest_invited_by": "U-ACTIVE"},
                    },
                    # Guest 2: past expiration, deleted sponsor in Slack
                    {
                        "id": "U-G2",
                        "name": "g2",
                        "deleted": False,
                        "is_ultra_restricted": True,
                        "profile": {
                            "email": "g2@partner.test",
                            "guest_expiration_ts": past_ts,
                            "guest_invited_by": "U-LEFT",
                        },
                    },
                    # Guest 3: future expiration, sponsor inactive in IdP
                    {
                        "id": "U-G3",
                        "name": "g3",
                        "deleted": False,
                        "is_restricted": True,
                        "profile": {
                            "email": "g3@partner.test",
                            "guest_expiration_ts": future_ts,
                            "guest_invited_by": "U-IDP-LEFT",
                        },
                    },
                    # Guest 4: future expiration, active sponsor -> clean
                    {
                        "id": "U-G4",
                        "name": "g4",
                        "deleted": False,
                        "is_restricted": True,
                        "profile": {
                            "email": "g4@partner.test",
                            "guest_expiration_ts": future_ts,
                            "guest_invited_by": "U-ACTIVE",
                        },
                    },
                    # Guest 5: already deleted -> ignored
                    {
                        "id": "U-G5",
                        "name": "g5",
                        "deleted": True,
                        "is_restricted": True,
                        "profile": {"email": "g5@partner.test"},
                    },
                ],
            })
        raise AssertionError(request.url.path)

    plugin = SlackPlugin(SlackConnector("xoxb-bot", client=httpx.Client(transport=httpx.MockTransport(handler))))
    issues = plugin.config_issues(_ctx("alice@acme.test"))
    got = sorted((i.code, i.subject) for i in issues)
    assert got == sorted([
        ("slack_guest_no_expiration", "g1@partner.test"),
        ("slack_guest_past_expiration", "g2@partner.test"),
        ("slack_guest_orphaned_sponsor", "g2@partner.test"),
        ("slack_guest_orphaned_sponsor", "g3@partner.test"),
    ])
    assert get_type("slack_guest_no_expiration").short == "Guest with no expiration"
    assert get_type("slack_guest_past_expiration").severity == "high"
    assert get_type("slack_guest_orphaned_sponsor").short == "Guest with orphaned sponsor"


def test_239_demo_data_world_emits_gcp_tombstone_and_slack_guest_issues() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    codes = {i.code for i in issues}
    assert {
        "gcp_deleted_iam_tombstone",
        "slack_guest_no_expiration",
        "slack_guest_past_expiration",
        "slack_guest_orphaned_sponsor",
    } <= codes
