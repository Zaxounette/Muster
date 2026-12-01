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
