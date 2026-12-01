from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type


def _ctx(*active_emails: str, scopes: tuple[str, ...] = ("projects/prod-app",)) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset({("gcp", "group", "eng")}),
        scopes=frozenset(scopes),
        active_emails=frozenset(active_emails),
    )


class _FakeExpansion:
    def __init__(self, groups: dict[str, set[str]]) -> None:
        self._groups = groups

    def expand_members(self, group: str) -> set[str]:
        return set(self._groups.get(group, set()))


def test_266_hmac_key_leaver_and_aged_flags_and_skips_fresh_sa() -> None:
    now = datetime.now(UTC)
    old_ts = (now - timedelta(days=220)).isoformat().replace("+00:00", "Z")
    fresh_ts = (now - timedelta(days=10)).isoformat().replace("+00:00", "Z")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/storage/v1/projects/prod-app/hmacKeys":
            return httpx.Response(200, json={"items": [
                {
                    "accessId": "GOOG-AGED",
                    "serviceAccountEmail": "svc@prod-app.iam.gserviceaccount.com",
                    "state": "ACTIVE",
                    "timeCreated": old_ts,
                },
                {
                    "accessId": "GOOG-LEAVER",
                    "serviceAccountEmail": "leaver@acme.test",
                    "state": "ACTIVE",
                    "timeCreated": fresh_ts,
                },
                {
                    "accessId": "GOOG-FRESH-SA",
                    "serviceAccountEmail": "svc@prod-app.iam.gserviceaccount.com",
                    "state": "ACTIVE",
                    "timeCreated": fresh_ts,
                },
                {
                    "accessId": "GOOG-INACTIVE",
                    "serviceAccountEmail": "leaver@acme.test",
                    "state": "INACTIVE",
                    "timeCreated": old_ts,
                },
            ]})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx("active@acme.test")) if i.code == "gcp_hmac_key_leaver_or_aged"]
    assert [(i.subject, i.severity) for i in issues] == [
        ("svc@prod-app.iam.gserviceaccount.com · prod-app", "high"),
        ("leaver@acme.test · prod-app", "high"),
    ]
    assert json.loads(issues[0].raw or "{}")["accessId"] == "GOOG-AGED"
    assert get_type("gcp_hmac_key_leaver_or_aged").short == "Aged or leaver GCS HMAC key"


def test_266_project_ssh_metadata_key_flags_entries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/compute/v1/projects/prod-app":
            return httpx.Response(200, json={
                "name": "prod-app",
                "commonInstanceMetadata": {
                    "items": [
                        {
                            "key": "ssh-keys",
                            "value": "bob:ssh-rsa AAAAB3Nza bob@acme.test\n# comment\nops:ssh-ed25519 AAAAC3Nza ops",
                        },
                    ],
                },
            })
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx("alice@acme.test")) if i.code == "gcp_project_ssh_metadata_key"]
    assert [i.subject for i in issues] == ["bob · prod-app", "ops · prod-app"]
    assert json.loads(issues[0].raw or "{}")["metadata_key"] == "ssh-keys"
    assert get_type("gcp_project_ssh_metadata_key").short == "Project-wide SSH metadata key"


def test_266_bucket_iam_risk_direct_public_domain_and_expanded_group() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/storage/v1/b":
            return httpx.Response(200, json={"items": [{"name": "acme-backups"}]})
        if path == "/storage/v1/b/acme-backups/iam":
            return httpx.Response(200, json={"bindings": [
                {"role": "roles/storage.objectViewer", "members": [
                    "allUsers",
                    "domain:acme.test",
                    "user:alice@acme.test",
                    "group:readers@acme.test",
                ]},
            ]})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    exp = _FakeExpansion({"readers@acme.test": {"alice@acme.test", "leaver@acme.test"}})
    plugin = GcpPlugin(gcp, groups=None, expansion=exp, organization="", asset_connector=gcp)  # type: ignore[arg-type]
    issues = [i for i in plugin.config_issues(_ctx("alice@acme.test")) if i.code == "gcp_bucket_iam_risk"]
    assert [i.subject for i in issues] == [
        "allUsers · gs://acme-backups",
        "domain:acme.test · gs://acme-backups",
        "user:alice@acme.test · gs://acme-backups",
        "leaver@acme.test via readers@acme.test · gs://acme-backups",
    ]
    assert "acme-backups -> readers@acme.test -> leaver@acme.test" in (issues[3].item or "")
    assert json.loads(issues[3].raw or "{}")["path"] == "acme-backups -> readers@acme.test -> leaver@acme.test"
    assert get_type("gcp_bucket_iam_risk").short == "GCS bucket IAM risk"


def test_266_refused_storage_and_compute_reads_report_config_unread() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/hmacKeys" in path or "/storage/v1/b" in path or "/compute/v1/projects/" in path:
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    gcp = GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(gcp, groups=None, expansion=None, organization="", asset_connector=gcp)  # type: ignore[arg-type]
    assert plugin.config_issues(_ctx("alice@acme.test")) == []
    unread_codes = {code for u in plugin.config_unread() for code in u.codes}
    assert {
        "gcp_hmac_key_leaver_or_aged",
        "gcp_project_ssh_metadata_key",
        "gcp_bucket_iam_risk",
    } <= unread_codes


def test_266_demo_data_world_emits_hmac_ssh_and_bucket_issues() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    codes = {i.code for i in issues}
    assert {
        "gcp_hmac_key_leaver_or_aged",
        "gcp_project_ssh_metadata_key",
        "gcp_bucket_iam_risk",
    } <= codes
