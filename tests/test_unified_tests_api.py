"""Tests for #62 unified GET /api/v1/tests endpoint."""

from __future__ import annotations

from sqlalchemy import delete

from muster.config import settings
from muster.db import get_session_factory
from muster.models import CheckSetting
from muster.scheduler import _run_once


def test_unified_tests_demo_data_filters_and_sorting(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    assert _run_once("full", None, get_session_factory()) is not None

    resp = client.get("/api/v1/tests")
    assert resp.status_code == 200
    body = resp.json()
    items = body["items"]
    assert len(items) > 0
    assert all(it["status"] != "deactivated" for it in items)
    assert body["summary"]["failing"] > 0
    assert body["summary"]["passing"] > 0

    rank = {"failing": 0, "not_provable": 1, "passing": 2, "deactivated": 3}
    phase_rank = {"stuck": 0, "transient": 1, "no_sla": 2}
    keys = [
        (rank[it["status"]], phase_rank[it["phase"]] if it["status"] == "failing" else 9)
        for it in items
    ]
    assert keys == sorted(keys)

    toggleable = next(it for it in items if it["can_toggle"] and it["category"] == "risk")
    try:
        off = client.put(f"/api/v1/finding-types/{toggleable['type_id']}/enabled", json={"enabled": False})
        assert off.status_code == 200

        default_after = client.get("/api/v1/tests").json()
        assert default_after["summary"]["deactivated"] >= 1
        assert all(it["status"] != "deactivated" for it in default_after["items"])

        deactivated_only = client.get("/api/v1/tests", params={"status": "deactivated"}).json()
        assert any(it["type_id"] == toggleable["type_id"] and it["status"] == "deactivated" for it in deactivated_only["items"])

        multi = client.get("/api/v1/tests", params={"app": "slack,workspace", "status": "failing,passing"}).json()
        assert len(multi["items"]) > 0
        assert all(it["app"] in {"slack", "workspace"} for it in multi["items"])
        assert all(it["status"] in {"failing", "passing"} for it in multi["items"])
    finally:
        session = get_session_factory()()
        session.execute(delete(CheckSetting).where(CheckSetting.type_id == toggleable["type_id"]))
        session.commit()
        session.close()
