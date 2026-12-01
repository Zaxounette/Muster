"""Connector management: test-before-save, write-only secrets, references, reload."""

from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete, select

from muster import connector_store, inventory, staleness
from muster.config import settings
from muster.connectors import plugin as plugin_mod
from muster.connectors.plugin import PluginSpec, TestCheck, TestReadResult
from muster.db import get_session_factory
from muster.models import AuditEvent, ConnectorConfig, Watermark

GOOD = "xoxb-good-secret-123456"


class Demo:
    apps = frozenset({"demo"})

    def __init__(self, token: str) -> None:
        self._token = token

    def observe(self, target, person):  # pragma: no cover - not used here
        raise NotImplementedError

    def test_read(self, context) -> TestReadResult:
        ok = self._token == GOOD
        return TestReadResult(checks=(TestCheck(
            "Verify token", "ok" if ok else "error", "token valid" if ok else "invalid_auth", "credential"),))


DEMO = PluginSpec(
    id="demo", provides=frozenset({"app:demo"}), requires_settings=("slack_token",),
    secret_settings=("slack_token",), optional_settings=("google_workspace_domain",),
    label="Demo app", factory=lambda s, _c: Demo(s.slack_token),
)


@pytest.fixture()
def demo(monkeypatch):
    plugins = {**plugin_mod.discover_plugins(), "demo": DEMO}
    for module in (plugin_mod, connector_store, inventory, staleness):
        monkeypatch.setattr(module, "discover_plugins", lambda: plugins)
    monkeypatch.setattr(settings, "secret_key", Fernet.generate_key().decode())
    yield
    session = get_session_factory()()
    session.execute(delete(ConnectorConfig))
    session.execute(delete(Watermark).where(Watermark.key == connector_store.VERSION_KEY))
    session.commit()
    session.close()


def put(client, plugin, body):
    return client.put(f"/api/v1/connectors/{plugin}/config", json=body)


def demo_view(client):
    body = client.get("/api/v1/connectors").json()
    return body, next(c for c in body["connectors"] if c["id"] == "demo")


def test_save_tests_first_and_secrets_stay_write_only(client, demo):
    body, demo_row = demo_view(client)
    assert body["secret_key_configured"] is True and demo_row["enabled"] is False
    assert demo_row["config"]["source"] == "environment"

    # A failed credential check refuses the save and shows why.
    bad = put(client, "demo", {"enabled": True, "secrets": {"slack_token": {"value": "xoxb-wrong"}}})
    assert bad.status_code == 422 and bad.json()["detail"]["test"]["status"] == "error"
    session = get_session_factory()()
    assert session.scalars(select(ConnectorConfig)).all() == []

    version = connector_store.config_version(session)
    ok = put(client, "demo", {"enabled": True, "secrets": {"slack_token": {"value": GOOD}},
                              "values": {"google_workspace_domain": "acme.test"}})
    assert ok.status_code == 200 and ok.json()["saved"] and ok.json()["test"]["status"] == "ok"
    assert ok.json()["changes"] == ["enabled", "google_workspace_domain", "slack_token"]

    session.expire_all()
    row = session.get(ConnectorConfig, ("7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", "demo"))
    assert GOOD not in row.secrets and json.loads(row.secrets)["slack_token"]["kind"] == "encrypted"
    assert connector_store.config_version(session) != version  # passes rebuild the world
    eff = connector_store.effective_settings(session)
    assert eff.slack_token == GOOD and "demo" in eff.plugins.split(",") and "demo_data" in eff.plugins.split(",")

    # Never returned: not in the inventory, not in the audit log.
    text = json.dumps(client.get("/api/v1/connectors").json())
    assert GOOD not in text
    _, demo_row = demo_view(client)
    field = next(f for f in demo_row["config"]["fields"] if f["name"] == "slack_token")
    assert field["secret_state"]["kind"] == "encrypted" and field["origin"] == "database"
    assert demo_row["enabled"] is True
    audit = session.scalars(select(AuditEvent).where(AuditEvent.action == "connector.config.update")).all()
    assert audit and all(GOOD not in (a.detail or "") for a in audit)
    session.close()


def test_references_and_their_limits(client, demo, monkeypatch, tmp_path):
    monkeypatch.setenv("MUSTER_CONNECTOR_DEMO_TOKEN", GOOD)
    ok = put(client, "demo", {"enabled": True, "secrets": {"slack_token": {"ref": "env:MUSTER_CONNECTOR_DEMO_TOKEN"}}})
    assert ok.status_code == 200
    _, demo_row = demo_view(client)
    field = next(f for f in demo_row["config"]["fields"] if f["name"] == "slack_token")
    assert field["secret_state"] == {**field["secret_state"], "kind": "ref", "ref": "env:MUSTER_CONNECTOR_DEMO_TOKEN"}

    off = put(client, "demo", {"secrets": {"slack_token": {"ref": "file:/etc/passwd"}}})
    assert off.status_code == 422 and "MUSTER_SECRET_FILE_DIR" in off.json()["detail"]
    monkeypatch.setattr(settings, "secret_file_dir", str(tmp_path))
    outside = put(client, "demo", {"secrets": {"slack_token": {"ref": f"file:{tmp_path}/../x"}}})
    assert outside.status_code == 422
    (tmp_path / "token").write_text(GOOD + "\n", encoding="utf-8")
    inside = put(client, "demo", {"secrets": {"slack_token": {"ref": f"file:{tmp_path / 'token'}"}}})
    assert inside.status_code == 200

    # Q2: an env: reference cannot name a core secret or another connector's setting.
    for name in ("MUSTER_SECRET_KEY", "MUSTER_OKTA_TOKEN", "DATABASE_URL"):
        refused = put(client, "demo", {"secrets": {"slack_token": {"ref": f"env:{name}"}}})
        assert refused.status_code == 422 and "MUSTER_CONNECTOR_" in refused.json()["detail"], name
    missing = put(client, "demo", {"secrets": {"slack_token": {"ref": "env:MUSTER_CONNECTOR_NOT_SET_ANYWHERE"}}})
    assert missing.status_code == 422 and "not set" in missing.json()["detail"]


def test_without_a_key_only_references_work(client, demo, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "")
    refused = put(client, "demo", {"secrets": {"slack_token": {"value": GOOD}}})
    assert refused.status_code == 422 and "MUSTER_SECRET_KEY" in refused.json()["detail"]
    assert client.get("/api/v1/connectors").json()["secret_key_configured"] is False


def test_the_connectors_must_still_work_together(client, demo):
    # Zero connectors is a normal state: disabling the last one is allowed, with a warning.
    off = put(client, "demo_data", {"enabled": False})
    assert off.status_code == 200 and any("no connector is enabled" in w for w in off.json()["warnings"])
    session = get_session_factory()()
    session.execute(delete(ConnectorConfig))
    session.commit()
    session.close()
    dry = put(client, "demo", {"enabled": True, "secrets": {"slack_token": {"value": GOOD}}, "dry_run": True})
    assert dry.status_code == 200 and dry.json()["saved"] is False
    session = get_session_factory()()
    assert session.scalars(select(ConnectorConfig)).all() == []
    session.close()


def test_a_fresh_install_adds_connectors_one_at_a_time(client, demo, monkeypatch):
    # MUSTER_CONNECTORS=none: no synthetic tenant in production, nothing selected.
    monkeypatch.setattr(settings, "connectors", "none")
    assert plugin_mod.selected_ids(settings) == []
    saved = put(client, "demo", {"enabled": True, "secrets": {"slack_token": {"value": GOOD}}})
    # Saved with a warning: no directory yet, so passes cannot run.
    assert saved.status_code == 200 and saved.json()["test"]["status"] == "ok"
    assert any("no directory" in w for w in saved.json()["warnings"])
    session = get_session_factory()()
    assert connector_store.effective_settings(session).plugins == "demo"
    session.close()


def test_zero_connectors_is_the_default_and_works(client, monkeypatch):
    from muster.config import Settings
    from muster.scheduler import _run_once

    assert Settings(_env_file=None, connectors="none").connectors == "none"
    assert Settings.model_fields["connectors"].default == "none"
    monkeypatch.setattr(settings, "connectors", "none")
    session = get_session_factory()()
    assert connector_store.world_for(session) is None
    session.close()
    assert _run_once("full", None, get_session_factory()) is None  # a pass reads nothing
    assert client.get("/api/v1/overview").json()["connectors"] == 0
    refused = client.post("/api/v1/reconcile")
    assert refused.status_code == 409 and "Settings > Integrations" in refused.json()["detail"]
    assert client.get("/api/v1/connectors").status_code == 200


def test_rotate_secrets_moves_every_secret_to_the_first_key(monkeypatch):
    """#37: after rotate-secrets, the old key can be removed and every secret still decrypts."""
    import json

    from muster import admin
    from muster.connector_store import SecretError, decrypt, encrypt, rotate_secrets

    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "secret_key", old)
    session = get_session_factory()()
    try:
        session.add(ConnectorConfig(tenant=settings.tenant, plugin_id="rotate-test", enabled=False,
                                    values="{}", secrets=json.dumps({
                                        "token": {"kind": "encrypted", "ciphertext": encrypt("s3cret")},
                                        "other": {"kind": "ref", "ref": "env:MUSTER_CONNECTOR_X"}})))
        session.commit()
        monkeypatch.setattr(settings, "secret_key", f"{new},{old}")
        assert rotate_secrets(session) >= 1
        monkeypatch.setattr(settings, "secret_key", new)  # the old key is gone
        row = session.get(ConnectorConfig, (settings.tenant, "rotate-test"))
        stored = json.loads(row.secrets)
        assert decrypt(stored["token"]["ciphertext"]) == "s3cret"
        assert stored["other"] == {"kind": "ref", "ref": "env:MUSTER_CONNECTOR_X"}
        # A secret no listed key can open is an error, not a silent skip.
        monkeypatch.setattr(settings, "secret_key", Fernet.generate_key().decode())
        with pytest.raises(SecretError):
            rotate_secrets(session)
        assert admin.build_parser().parse_args(["rotate-secrets"]).command == "rotate-secrets"
    finally:
        session.execute(delete(ConnectorConfig).where(ConnectorConfig.plugin_id == "rotate-test"))
        session.commit()
        session.close()


def test_disabling_demo_data_purges_synced_data_and_stays_off(client, monkeypatch):
    """Disabling demo_data purges all demo rows while preserving SpecVersion, AuditEvent, and config."""
    from muster.models import (
        ChangeEventRow,
        ConnectorHealth,
        CoverageGap,
        DirectoryAccount,
        Finding,
        Grant,
        GrantPeriod,
        HopState,
        Leaver,
        ReconcileRun,
        Risk,
        RiskStep,
        SpecVersion,
        VendorIncident,
        VendorStatus,
    )
    from muster.scheduler import _run_once

    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    session_factory = get_session_factory()

    # Seed full demo_data world via a reconcile pass.
    assert _run_once("full", None, session_factory) is not None
    before_overview = client.get("/api/v1/overview").json()
    assert before_overview["grants"]["total"] > 0
    assert client.get("/api/v1/grants").json()["grants"]
    assert client.get("/api/v1/people").json()["people"]

    session = session_factory()
    try:
        spec_count_before = len(session.scalars(select(SpecVersion)).all())
        assert spec_count_before >= 1
        assert len(session.scalars(select(Grant)).all()) > 0
        assert len(session.scalars(select(Finding)).all()) > 0
        assert len(session.scalars(select(DirectoryAccount)).all()) > 0
    finally:
        session.close()

    # Dry-run disable must NOT purge anything.
    dry = put(client, "demo_data", {"enabled": False, "dry_run": True})
    assert dry.status_code == 200 and dry.json()["saved"] is False
    session = session_factory()
    try:
        assert len(session.scalars(select(Grant)).all()) > 0
    finally:
        session.close()

    # Real disable purges all demo rows and keeps demo_data off across scheduler ticks & API reads.
    off = put(client, "demo_data", {"enabled": False})
    assert off.status_code == 200 and off.json()["saved"] is True

    session = session_factory()
    try:
        eff = connector_store.effective_settings(session)
        assert plugin_mod.selected_ids(eff) == []
        assert connector_store.world_for(session) is None

        for model in (
            Finding, HopState, Grant, RiskStep, Risk, GrantPeriod,
            DirectoryAccount, Leaver, CoverageGap, ChangeEventRow,
            ConnectorHealth, VendorIncident, VendorStatus, ReconcileRun,
        ):
            assert session.scalars(select(model)).all() == [], model.__name__

        assert len(session.scalars(select(SpecVersion)).all()) == spec_count_before
        assert session.scalars(select(AuditEvent).where(AuditEvent.action == "connector.config.update")).all()
        assert session.get(Watermark, connector_store.VERSION_KEY) is not None
        assert session.scalars(select(Watermark).where(Watermark.key != connector_store.VERSION_KEY)).all() == []
    finally:
        session.close()

    # Subsequent scheduler tick must do nothing and API endpoints must be clean/empty.
    assert _run_once("full", None, session_factory) is None
    overview = client.get("/api/v1/overview").json()
    assert overview["connectors"] == 0
    assert overview["grants"]["total"] == 0
    assert overview["findings"]["open"] == 0
    assert overview["vendor_status"] == []
    assert overview["active_incidents"] == []
    assert overview["last_run"] is None
    assert client.get("/api/v1/grants").json()["grants"] == []
    assert client.get("/api/v1/finding-groups").json()["groups"] == []
    assert client.get("/api/v1/people").json()["people"] == []
    connectors_resp = client.get("/api/v1/connectors")
    assert connectors_resp.status_code == 200
    demo_row = next(c for c in connectors_resp.json()["connectors"] if c["id"] == "demo_data")
    assert demo_row["enabled"] is False
    assert demo_row.get("health") is None

    # Re-enabling demo_data immediately syncs and repopulates the UI without clicking Retest all.
    on = put(client, "demo_data", {"enabled": True})
    assert on.status_code == 200 and on.json()["saved"] is True
    overview_after = client.get("/api/v1/overview").json()
    assert overview_after["grants"]["total"] > 0
    assert overview_after["findings"]["open"] > 0
    assert client.get("/api/v1/grants").json()["grants"]
    assert client.get("/api/v1/finding-groups").json()["groups"]
    assert client.get("/api/v1/people").json()["people"]

    # Clean up ConnectorConfig row created by this test.
    session = session_factory()
    try:
        session.execute(delete(ConnectorConfig).where(ConnectorConfig.plugin_id == "demo_data"))
        session.execute(delete(Watermark).where(Watermark.key == connector_store.VERSION_KEY))
        session.commit()
    finally:
        session.close()
