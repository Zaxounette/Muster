"""Connector field labels from the plugins (design critique, Later 15)."""

from __future__ import annotations

from dataclasses import replace

from muster.connectors.plugin import PluginSpec, discover_plugins, setting_label


def test_plugins_label_their_settings():
    okta = discover_plugins()["okta"]
    assert setting_label(okta, "okta_org_url") == "Org URL"
    assert setting_label(okta, "okta_token") == "API token (read-only admin)"


def test_fallback_label_from_the_name():
    spec = PluginSpec(id="acme", provides=frozenset())
    assert setting_label(spec, "acme_api_url") == "API URL"  # the plugin id goes, acronyms stay
    assert setting_label(spec, "tenant_id") == "Tenant ID"
    assert setting_label(replace(spec, setting_labels={"tenant_id": "Tenant"}), "tenant_id") == "Tenant"


def test_inventory_and_config_carry_the_labels(client):
    connectors = {c["id"]: c for c in client.get("/api/v1/connectors").json()["connectors"]}
    rows = {s["name"]: s for s in connectors["okta"]["settings"]}
    assert rows["MUSTER_OKTA_ORG_URL"]["label"] == "Org URL"
    fields = {f["env"]: f for f in connectors["okta"]["config"]["fields"]}
    assert fields["MUSTER_OKTA_ORG_URL"]["label"] == "Org URL"
    assert fields["MUSTER_OKTA_TOKEN"]["label"] == "API token (read-only admin)"
    assert set(fields) == {
        "MUSTER_OKTA_ORG_URL",
        "MUSTER_OKTA_TOKEN",
        "MUSTER_OKTA_CLIENT_ID",
        "MUSTER_OKTA_PRIVATE_KEY",
        "MUSTER_OKTA_KEY_ID",
    }
    gcp_fields = {f["name"]: f for f in connectors["gcp"]["config"]["fields"]}
    assert list(gcp_fields) == ["google_service_account_json"]
    ws_fields = {f["name"]: f for f in connectors["workspace"]["config"]["fields"]}
    assert list(ws_fields) == ["google_workspace_domain", "google_service_account_json"]


def test_env_service_account_file_marks_json_field_configured(client, monkeypatch):
    from muster.config import settings

    monkeypatch.setattr(settings, "google_service_account_file", "/var/secrets/gcp-sa.json")
    connectors = {c["id"]: c for c in client.get("/api/v1/connectors").json()["connectors"]}
    gcp_field = connectors["gcp"]["config"]["fields"][0]
    assert gcp_field["name"] == "google_service_account_json"
    assert gcp_field["origin"] == "environment"
    assert gcp_field["configured"] is True
    gcp_settings = {s["name"]: s for s in connectors["gcp"]["settings"]}
    assert gcp_settings["MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON"]["configured"] is True
