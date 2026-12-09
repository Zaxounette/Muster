"""Tests for EPIC #85 (#82, #83): baseline/lifecycle-agnostic grouping, SLA floors, and per-run evidence."""

from __future__ import annotations

from sqlalchemy import select

from muster.api import get_spec
from muster.config import settings
from muster.db import get_session_factory
from muster.models import TestRunEvidence, sla_floor_for, sla_minutes_for
from muster.scheduler import _run_once


def test_sla_floors_reset_to_unknown_until_recalibrated() -> None:
    spec = get_spec()
    # Floors are preserved in architecture but reset to None ("Unknown") pending 3-tier recalibration.
    assert sla_floor_for("gcp", "iam_binding") is None
    assert sla_floor_for("workspace", "google_group") is None
    assert sla_minutes_for("active", spec, app="gcp", step="iam_binding") == spec.sla_minutes
    # Risk / posture checks have no grace-window delay (immediate breach).
    assert sla_minutes_for("config", spec, app="gcp") is None
    assert sla_minutes_for("unexplained", spec, app="workspace") is None


def test_evidence_runs_and_resource_metadata_on_test_detail(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    sf = get_session_factory()
    assert _run_once("full", None, sf) is not None

    with sf() as db:
        rows = db.scalars(select(TestRunEvidence)).all()
        assert len(rows) > 0

    groups = client.get("/api/v1/finding-groups").json()["groups"]
    iam_group = next(g for g in groups if g["root"]["kind"] == "iam_binding")
    detail = client.get(f"/api/v1/finding-groups/{iam_group['id']}").json()

    # Baseline- & lifecycle-agnostic header fields + last_synced_at on every test.
    assert isinstance(detail["lifecycles"], list) and len(detail["lifecycles"]) >= 1
    assert detail["logic"]["sla_policy"]["floor_minutes"] is None
    assert detail["last_synced_at"]
    assert isinstance(detail["evidence_runs"], list) and len(detail["evidence_runs"]) >= 1
    assert all("run_id" in r and "ran_at" in r and "observations" in r for r in detail["evidence_runs"])

    # Every test in /api/v1/tests also carries last_synced_at.
    tests_resp = client.get("/api/v1/tests").json()
    assert tests_resp["items"]
    assert all(it.get("last_synced_at") for it in tests_resp["items"])

    # Every evaluated user (failing, pending, passing) carries resource_type.
    for m in detail["members"] + detail["passing_members"]:
        assert m.get("resource_type"), f"missing resource_type on {m}"
        if m.get("app") == "gcp":
            assert m.get("resource_url", "").startswith("https://console.cloud.google.com/")
