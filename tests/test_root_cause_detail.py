"""Tests for #63 real database-backed root-cause detail queries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from muster.config import settings
from muster.db import get_session_factory
from muster.models import GrantPeriod, ReconcileRun
from muster.scheduler import _run_once


def test_root_cause_detail_passing_logic_and_sla_history(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    session_factory = get_session_factory()
    assert _run_once("full", None, session_factory) is not None

    groups = client.get("/api/v1/finding-groups").json()["groups"]
    access_group = next(g for g in groups if g["issue"] == "break" and g["phase"] == "stuck")
    risk_group = next(g for g in groups if g["issue"] == "risk")

    # 1. Access group detail: real passing_members, real baseline logic, real sla_history.
    access_detail = client.get(f"/api/v1/finding-groups/{access_group['id']}").json()
    assert access_detail["passing_count"] == len(access_detail["passing_members"])
    assert all(m["result"] == "conformant" and m["app"] == access_group["app"] for m in access_detail["passing_members"])

    logic = access_detail["logic"]
    assert logic["kind"] == "access"
    assert len(logic["baselines"]) >= 1
    assert all("when" in b and b["when"] for b in logic["baselines"])

    sla = access_detail["sla_history"]
    assert len(sla["days"]) == 30
    # Fresh install only ran today (plus synthetic history if any): most days are unmonitored, never fake green!
    assert sla["summary"]["unmonitored_days"] > 0
    assert sla["summary"]["monitored_days"] >= 1
    for day in sla["days"]:
        assert set(day.keys()) == {"date", "status"}
        assert day["status"] in {"met", "missed", "unmonitored"}
        assert "age_minutes" not in day and "duration_seconds" not in day

    # 2. Risk group detail: empty passing_members, real check catalog logic.
    risk_detail = client.get(f"/api/v1/finding-groups/{risk_group['id']}").json()
    assert risk_detail["passing_members"] == []
    assert risk_detail["passing_count"] == 0
    assert risk_detail["logic"]["kind"] == "risk"
    assert risk_detail["logic"]["check"]["type_id"] == risk_group["type_id"]
    assert risk_detail["logic"]["check"]["title"]

    # 3. Verify met vs missed vs unmonitored with explicit ReconcileRun + GrantPeriod rows.
    session = session_factory()
    now = datetime.now(UTC).replace(tzinfo=None)
    day_clean = now - timedelta(days=5)
    day_missed = now - timedelta(days=3)
    target_gid = access_group["members"][0]["grant_id"]
    try:
        session.add(ReconcileRun(id="run-clean-d5", scope="full", started_at=day_clean, status="ok"))
        session.add(ReconcileRun(id="run-missed-d3", scope="full", started_at=day_missed, status="ok"))
        session.add(
            GrantPeriod(
                tenant=settings.tenant,
                grant_id=target_gid,
                person_id="u-test",
                baseline_id=access_group["baseline_id"],
                app=access_group["app"],
                state_hash="h1",
                result="drifted",
                phase="stuck",
                verification="verified",
                expected="member",
                actual="missing",
                hops="[]",
                first_seen_at=day_missed - timedelta(hours=2),
                last_confirmed_at=day_missed,
                ended_at=day_missed + timedelta(hours=1),
            )
        )
        session.commit()

        updated = client.get(f"/api/v1/finding-groups/{access_group['id']}").json()["sla_history"]
        by_date = {d["date"]: d["status"] for d in updated["days"]}
        assert by_date[day_clean.date().isoformat()] == "met"
        assert by_date[day_missed.date().isoformat()] == "missed"
        assert by_date[(now - timedelta(days=10)).date().isoformat()] == "unmonitored"
    finally:
        session.execute(delete(ReconcileRun).where(ReconcileRun.id.in_(("run-clean-d5", "run-missed-d3"))))
        session.execute(delete(GrantPeriod).where(GrantPeriod.state_hash == "h1"))
        session.commit()
        session.close()
