"""First-run setup checklist (design critique, Later 13)."""

from __future__ import annotations

from muster.config import settings


def test_setup_with_the_synthetic_tenant(client):
    s = client.get("/api/v1/setup").json()
    steps = {step["key"]: step for step in s["steps"]}
    assert [st["key"] for st in s["steps"]] == ["hris", "directory", "apps", "baselines"]
    assert [st["necessary"] for st in s["steps"]] == [False, True, True, True]
    # The synthetic tenant provides the directory and every app.
    assert steps["directory"]["done"] and steps["apps"]["done"]
    assert steps["apps"]["apps_missing"] == []
    # Choices come from the registry, without the dev-only plugin.
    labels = [c["label"] for c in steps["directory"]["choices"]]
    assert "Okta" in labels and "Demo data" not in labels
    assert all(c["description"] for c in steps["apps"]["choices"])
    assert s["done"] == sum(st["done"] for st in s["steps"])


def test_confirming_the_baselines_is_audited(client):
    after = client.post("/api/v1/setup/baselines-reviewed").json()
    step = next(st for st in after["steps"] if st["key"] == "baselines")
    assert step["done"] and step["reviewed_by"]
    events = client.get("/api/v1/audit", params={"action": "setup.baselines_reviewed"})
    if events.status_code == 200:
        assert any(e["action"] == "setup.baselines_reviewed" for e in events.json().get("events", []))


def test_setup_with_zero_connectors(client, monkeypatch):
    monkeypatch.setattr(settings, "connectors", "none")
    monkeypatch.setattr(settings, "plugins", "")
    s = client.get("/api/v1/setup").json()
    steps = {step["key"]: step for step in s["steps"]}
    assert s["connectors"] == 0
    assert not steps["directory"]["done"]
    assert steps["apps"]["blocked"] and not steps["apps"]["done"]
    assert sorted(steps["apps"]["apps_missing"]) == sorted(steps["apps"]["apps_used"])
    assert s["necessary_open"] >= 2
