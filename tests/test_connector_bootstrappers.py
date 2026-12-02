"""Tests for #52 1-Click Zero-Trust Integration Bootstrappers."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import yaml

from muster.connector_bootstrappers import bootstrap_for


def test_slack_bootstrapper_manifest_is_valid_and_read_only() -> None:
    data = bootstrap_for("slack")
    assert data is not None
    url = data["action_url"]
    assert url.startswith("https://api.slack.com/apps?new_app=1&manifest_yaml=")
    parsed_qs = parse_qs(urlparse(url).query)
    manifest = yaml.safe_load(parsed_qs["manifest_yaml"][0])
    bot_scopes = manifest["oauth_config"]["scopes"]["bot"]
    assert set(bot_scopes) == {"users:read", "users:read.email", "usergroups:read"}
    assert all(":write" not in s and s != "admin" for s in bot_scopes)


def test_gcp_workspace_okta_bootstrappers_have_no_write_scopes() -> None:
    gcp = bootstrap_for("gcp")
    assert gcp is not None
    assert "roles/iam.securityReviewer" in gcp["snippet"]
    assert "roles/owner" not in gcp["snippet"]
    assert "roles/editor" not in gcp["snippet"]
    assert gcp["action_url"] == "https://shell.cloud.google.com/"

    ws = bootstrap_for("workspace")
    assert ws is not None
    scopes = ws["snippet"].split(",")
    assert all(s.endswith(".readonly") or s == "https://www.googleapis.com/auth/logging.read" for s in scopes)
    assert ws["action_url"] == "https://admin.google.com/ac/owl/domainwidedelegation"

    okta = bootstrap_for("okta")
    assert okta is not None
    assert "okta.users.read" in okta["snippet"]
    assert ".manage" not in okta["snippet"]
    assert len(okta["steps"]) >= 3


def test_demo_data_and_unknown_return_none_and_api_endpoint_works(client) -> None:
    assert bootstrap_for("demo_data") is None
    assert bootstrap_for("nonexistent") is None

    ok_slack = client.get("/api/v1/connectors/slack/bootstrap")
    assert ok_slack.status_code == 200
    assert ok_slack.json()["plugin_id"] == "slack"
    assert ok_slack.json()["bootstrap"]["action_label"] == "Create Slack App"

    ok_demo = client.get("/api/v1/connectors/demo_data/bootstrap")
    assert ok_demo.status_code == 200
    assert ok_demo.json() == {"plugin_id": "demo_data", "bootstrap": None}

    missing = client.get("/api/v1/connectors/not_a_plugin/bootstrap")
    assert missing.status_code == 404
