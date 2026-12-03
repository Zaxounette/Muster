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

    rank = {"failing": 0, "pending": 1, "not_provable": 2, "passing": 3, "deactivated": 4}
    phase_rank = {"stuck": 0, "transient": 1, "no_sla": 2}
    keys = [
        (rank[it["status"]], phase_rank[it["phase"]] if it["status"] in {"failing", "pending"} else 9)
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

        stuck_only = client.get("/api/v1/tests", params={"status": "failing", "phase": "stuck"}).json()
        assert len(stuck_only["items"]) > 0
        assert all(it["status"] == "failing" and it["phase"] == "stuck" for it in stuck_only["items"])

        transient_only = client.get("/api/v1/tests", params={"status": "failing", "phase": "transient"}).json()
        assert all(it["status"] == "failing" and it["phase"] == "transient" for it in transient_only["items"])

        all_rows = client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
        assert any(it["category"] == "access" for it in all_rows)
        assert "pending" in body["summary"]
        assert all(it["status"] in {"failing", "pending", "passing", "deactivated", "not_provable"} for it in all_rows)
        assert client.get("/api/v1/finding-groups/access:all:workspace").status_code == 200
        assert any(it["id"].startswith("type:") for it in all_rows)
        assert any(it["status"] == "deactivated" for it in all_rows)
        for it in all_rows:
            assert it["detail_route"] == f"/rc/{it['display_id']}"
            detail_resp = client.get(f"/api/v1/finding-groups/{it['id']}")
            assert detail_resp.status_code == 200, f"failed for {it['id']}"
            detail = detail_resp.json()
            assert detail["id"] == it["id"]
            assert "passing_members" in detail
            assert "logic" in detail
            assert "sla_history" in detail

        passing_type = next(it for it in all_rows if it["id"].startswith("type:") and it["status"] == "passing")
        try:
            assert client.put(f"/api/v1/finding-types/{passing_type['type_id']}/enabled", json={"enabled": False}).status_code == 200
            deact_detail = client.get(f"/api/v1/finding-groups/{passing_type['id']}")
            assert deact_detail.status_code == 200
            assert deact_detail.json()["status"] == "deactivated"
            assert deact_detail.json()["enabled"] is False
        finally:
            s2 = get_session_factory()()
            s2.execute(delete(CheckSetting).where(CheckSetting.type_id == passing_type["type_id"]))
            s2.commit()
            s2.close()
    finally:
        session = get_session_factory()()
        session.execute(delete(CheckSetting).where(CheckSetting.type_id == toggleable["type_id"]))
        session.commit()
        session.close()
