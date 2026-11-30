"""Baselines stored and versioned in the database, with an optional file lock."""

from __future__ import annotations

import pytest
import yaml
from sqlalchemy import select

from muster import specstore
from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import AuditEvent, Grant
from muster.scheduler import _run_once


def live(client) -> dict:
    return client.get("/api/v1/spec").json()


def original_yaml() -> str:
    return specstore.read_file()


@pytest.fixture()
def restore_after(client):
    yield
    body = live(client)
    if body["yaml"] != original_yaml():
        client.put("/api/v1/spec", json={"yaml": original_yaml(), "reason": "Test cleanup: original spec"})


def test_file_is_imported_as_version_one(client):
    body = live(client)
    assert body["tenant"] == "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e" and len(body["spec"]["baselines"]) == 7
    versions = client.get("/api/v1/spec/versions").json()["versions"]
    first = versions[-1]
    assert first["version"] == 1 and first["source"] == "file" and first["created_by"] == "system"
    assert client.get("/api/v1/spec/versions/1").json()["yaml"] == original_yaml()


def test_publish_versions_conflicts_and_no_op(client, restore_after):
    body = live(client)
    base = body["version"]["version"]
    edited = body["yaml"].replace("sla_minutes: 60", "sla_minutes: 90")
    response = client.put("/api/v1/spec", json={"yaml": edited, "reason": "Longer SLA", "base_version": base})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created"] and result["version"]["version"] == base + 1
    assert result["version"]["source"] == "api"
    assert get_spec().sla_minutes == 90  # live at once, no restart

    # The same text again is not a new version.
    again = client.put("/api/v1/spec", json={"yaml": edited, "base_version": base + 1}).json()
    assert again["created"] is False and again["version"]["version"] == base + 1
    # An editor that started from the old version gets a conflict.
    stale = client.put("/api/v1/spec", json={"yaml": edited.replace("90", "120"), "base_version": base})
    assert stale.status_code == 409
    # The dashboard labels its own publishes.
    ui = client.put("/api/v1/spec", json={"yaml": edited.replace("90", "75")},
                    headers={"X-BW-Client": "dashboard"}).json()
    assert ui["version"]["source"] == "ui"

    session = get_session_factory()()
    try:
        events = session.scalars(select(AuditEvent).where(AuditEvent.action == "spec.publish")).all()
        assert any(e.target_id == str(base + 1) for e in events)
    finally:
        session.close()


def test_removal_needs_a_reason_and_restore_brings_it_back(client, restore_after):
    body = live(client)
    data = yaml.safe_load(body["yaml"])
    data["baselines"] = [b for b in data["baselines"] if b["id"] != "finance"]
    text = specstore.dump(data)

    refused = client.put("/api/v1/spec", json={"yaml": text})
    assert refused.status_code == 422 and "reason" in refused.json()["detail"]

    done = client.put("/api/v1/spec", json={"yaml": text, "reason": "Finance moves to another tool"}).json()
    assert done["summary"]["losses"] > 0
    assert "finance" not in [b.id for b in get_spec().baselines]

    restored = client.post("/api/v1/spec/versions/1/restore", json={"reason": "Undo the finance removal"}).json()
    assert restored["version"]["source"] == "restore" and restored["version"]["restored_from"] == 1
    assert live(client)["yaml"] == original_yaml()


def test_publish_refuses_unreadable_apps_bad_rules_and_tenant_change(client):
    data = yaml.safe_load(live(client)["yaml"])
    data["baselines"][0]["grant"].append({"app": "notion", "group": "support"})
    response = client.put("/api/v1/spec", json={"yaml": specstore.dump(data), "reason": "Add Notion"})
    assert response.status_code == 422 and "notion" in response.json()["detail"]

    data = yaml.safe_load(live(client)["yaml"])
    data["baselines"][0]["when"] = "__import__('os')"
    assert client.put("/api/v1/spec", json={"yaml": specstore.dump(data)}).status_code == 422

    data = yaml.safe_load(live(client)["yaml"])
    data["tenant"] = "other"
    assert client.put("/api/v1/spec", json={"yaml": specstore.dump(data)}).status_code == 422
    assert live(client)["yaml"] == original_yaml()


def test_preview_says_what_publish_needs(client):
    data = yaml.safe_load(live(client)["yaml"])
    data["baselines"] = [b for b in data["baselines"] if b["id"] != "finance"]
    preview = client.post("/api/v1/spec/preview", json={"proposed": specstore.dump(data)}).json()
    assert preview["publish"] == {"blocked": [], "needs_reason": True}


def test_baseline_resource_api_and_next_pass_uses_it(client, restore_after):
    listed = client.get("/api/v1/baselines").json()
    assert len(listed["baselines"]) == 7 and listed["spec_version"] >= 1
    assert client.get("/api/v1/baselines/finance").json()["when"] == 'department == "Finance"'

    body = {"when": 'department == "Engineering"',
            "grant": [{"app": "workspace", "group": "eng-oncall"}], "reason": "On-call group"}
    created = client.put("/api/v1/baselines/eng-oncall", json=body).json()
    assert created["created"] and created["baseline"]["id"] == "eng-oncall"
    # Applying the same resource again is a no-op (Terraform re-apply).
    again = client.put("/api/v1/baselines/eng-oncall", json=body).json()
    assert again["created"] is False and again["version"]["version"] == created["version"]["version"]

    # The scheduler reads the live version on its next pass.
    _run_once("full", DemoDataWorld(), get_session_factory())
    session = get_session_factory()()
    try:
        grants = session.scalars(select(Grant).where(Grant.baseline_id == "eng-oncall")).all()
        assert grants
    finally:
        session.close()

    assert client.put("/api/v1/baselines/Bad Id", json=body).status_code == 422
    gone = client.delete("/api/v1/baselines/eng-oncall", params={"reason": "Not needed after all"})
    assert gone.status_code == 200
    assert client.get("/api/v1/baselines/eng-oncall").status_code == 404
    _run_once("full", DemoDataWorld(), get_session_factory())
