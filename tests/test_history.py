from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors import demo_data as demo_data_module
from muster.db import get_session_factory
from muster.history import prune
from muster.models import GrantPeriod, utcnow
from muster.service import reconcile

MAYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:support-l1:workspace:auto:app-support-l1:u-uhura"
HANA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:workspace:auto:eng-platform:u-torres"


def run(world: DemoDataWorld | None = None, scope: str = "full") -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), world or DemoDataWorld(), scope=scope)
    finally:
        session.close()


def periods(grant_id: str) -> list[GrantPeriod]:
    session = get_session_factory()()
    try:
        return list(session.scalars(
            select(GrantPeriod).where(GrantPeriod.grant_id == grant_id).order_by(GrantPeriod.id)
        ))
    finally:
        session.close()


def test_unchanged_passes_extend_one_period_instead_of_adding_rows():
    run()
    before = periods(HANA)
    open_before = [p for p in before if p.ended_at is None]
    assert len(open_before) == 1
    runs_before = open_before[0].runs

    run()
    run(scope="fast")
    after = periods(HANA)
    assert len(after) == len(before)  # no new rows for unchanged state
    current = next(p for p in after if p.ended_at is None)
    assert current.runs == runs_before + 2
    assert current.last_run_id != current.first_run_id
    assert current.last_confirmed_at >= current.first_seen_at


def test_a_fix_and_a_regression_are_new_periods_with_changes(monkeypatch, client):
    run()
    start = len(periods(MAYA))

    # Fixed: Maya's membership finally arrives in Workspace.
    monkeypatch.delitem(demo_data_module.DEFECTS, ("workspace", "app-support-l1", "u-uhura"))
    monkeypatch.setitem(demo_data_module.APP_GROUPS, ("workspace", "app-support-l1"), {"u-uhura"})
    run()
    monkeypatch.undo()
    # Broken again: the original defect is back.
    run()

    timeline = periods(MAYA)[start - 1:]
    assert [p.result for p in timeline] == ["drifted", "conformant", "drifted"]
    assert timeline[0].end_reason == "changed" and timeline[1].end_reason == "changed"
    assert timeline[2].ended_at is None

    detail = client.get(f"/api/v1/grants/{MAYA}").json()
    newest, fixed = detail["history"][0], detail["history"][1]
    assert newest["ongoing"] is True and newest["result"] == "drifted"
    assert fixed["result"] == "conformant" and fixed["ongoing"] is False
    fields = {c["field"]: c for c in fixed["changes"]}
    assert fields["result"] == {"field": "result", "from": "drifted", "to": "conformant"}
    assert fields["hop:app_state"]["to"] == "ok"
    assert isinstance(fixed["duration_seconds"], int) and fixed["duration"]
    assert detail["history_total"] >= 3
    assert detail["history_since"]


class _WithoutHana(DemoDataWorld):
    """Hana left: gone from the directory and from every IdP group."""

    def people(self):
        return [p for p in super().people() if p.id != "u-torres"]

    def idp_group(self, group):
        return super().idp_group(group) - {"u-torres"}


def test_withdrawn_grant_closes_its_period():
    run()
    run(_WithoutHana())
    closed = periods(HANA)[-1]
    assert closed.ended_at is not None and closed.end_reason == "withdrawn"

    run()  # back again: a fresh period starts
    assert periods(HANA)[-1].ended_at is None


def test_retention_prunes_only_old_closed_periods():
    run()
    session = get_session_factory()()
    try:
        now = utcnow()
        old = GrantPeriod(
            tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", grant_id="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:test:old", person_id="u-x", baseline_id="b",
            app="workspace", state_hash="x", result="drifted", verification="config_and_logs",
            expected="", actual="", hops="[]", changes="[]",
            first_seen_at=now - timedelta(days=400), last_confirmed_at=now - timedelta(days=399),
            ended_at=now - timedelta(days=399), end_reason="changed", runs=1,
        )
        session.add(old)
        session.commit()
        assert prune(session, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", 0, now) == 0  # 0 = keep forever
        assert prune(session, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", 365, now) == 1
        session.commit()
        assert all(p.ended_at is None or p.ended_at > now - timedelta(days=365)
                   for p in session.scalars(select(GrantPeriod)))
    finally:
        session.close()


def test_grant_detail_returns_history_periods(client):
    run()
    resp = client.get(f"/api/v1/grants/{MAYA}")
    assert resp.status_code == 200
    assert resp.json()["history"]
