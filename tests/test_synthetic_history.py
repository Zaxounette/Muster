"""Synthetic dev-tenant history. Runs last (file order) because it back-fills."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.demo_data import PLUGIN
from muster.db import get_session_factory
from muster.models import Finding, GrantPeriod, utcnow
from muster.service import reconcile

MAYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:support-l1:workspace:auto:app-support-l1:u-uhura"
SAM = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:people-ops:workspace:auto:people-ops:u-picard"
HANA_GROUP = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:group:eng-platform:u-torres"
HANA_FED = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:federation:eng-platform:u-torres"
RAF = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:workspace:auto:eng-platform:u-obrien"


def timeline(session, grant_id):
    return list(session.scalars(
        select(GrantPeriod).where(GrantPeriod.grant_id == grant_id)
        .order_by(GrantPeriod.first_seen_at, GrantPeriod.id)
    ))


def seeded_session():
    session = get_session_factory()()
    reconcile(session, get_spec(), DemoDataWorld())
    PLUGIN.dev_seed(session, get_spec(), utcnow())
    return session


def test_seed_is_anchored_on_the_finding_and_the_sla():
    session = seeded_session()
    try:
        finding = session.scalars(
            select(Finding).where(Finding.grant_id == MAYA, Finding.status != "closed")
        ).one()
        periods = timeline(session, MAYA)
        drifted = [p for p in periods if p.result == "drifted"]
        # A new hire: the grant's history begins with the drift itself.
        assert periods[0].first_seen_at == finding.first_seen
        assert periods[0].phase == "transient" and periods[0].synthetic
        sla = timedelta(minutes=get_spec().sla_minutes)
        stuck = next(p for p in drifted if p.phase == "stuck")
        assert stuck.first_seen_at == finding.first_seen + sla
        assert {"field": "phase", "from": "transient", "to": "stuck"} in __import__("json").loads(stuck.changes)
        # No gap and no overlap between consecutive periods.
        for before, after in zip(periods, periods[1:], strict=False):
            assert before.ended_at == after.first_seen_at
    finally:
        session.close()


def test_healthy_grant_shows_a_past_breakage_and_fix():
    session = seeded_session()
    try:
        periods = timeline(session, SAM)
        # Broken for 190 minutes: transient for the SLA, then stuck, then fixed.
        assert [(p.result, p.phase) for p in periods[:4]] == [
            ("conformant", None), ("drifted", "transient"), ("drifted", "stuck"), ("conformant", None),
        ]
        assert all(p.synthetic for p in periods[:4])
        fixed = periods[3]
        assert {"field": "result", "from": "drifted", "to": "conformant"} in __import__("json").loads(fixed.changes)
        # The two GCP grants of one person get their own scripts.
        assert "drifted" in [p.result for p in timeline(session, HANA_GROUP)]
        # Her federation grant has no scripted episode: nothing is invented there.
        assert {p.result for p in timeline(session, HANA_FED)} == {"conformant"}
        # Regression: conformant from hire until the out-of-band removal.
        raf = timeline(session, RAF)
        assert raf[0].result == "conformant" and raf[-1].result == "drifted"
    finally:
        session.close()


def test_seed_runs_once_and_real_history_continues():
    session = seeded_session()
    try:
        before = len(timeline(session, SAM))
        assert PLUGIN.dev_seed(session, get_spec(), utcnow()) == 0
        reconcile(session, get_spec(), DemoDataWorld())
        after = timeline(session, SAM)
        assert len(after) == before  # unchanged pass extends the open period
        assert after[-1].ended_at is None and after[-1].runs > 1
    finally:
        session.close()


PRIYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:sales-emea:slack:auto:sales-emea:u-kira"


def test_synthetic_outage_interrupts_history_and_no_impact_changes_nothing():
    session = seeded_session()
    try:
        periods = timeline(session, PRIYA)
        failed = [p for p in periods if p.actual == "read failed" and p.synthetic]
        assert len(failed) == 1
        outage = failed[0]
        # Its own period, attributed to the synthetic Slack incident.
        assert outage.outage_effect in ("outage", "partial")
        assert "(demo)" in __import__("json").loads(outage.outage)["title"]
        index = periods.index(outage)
        assert periods[index - 1].ended_at == outage.first_seen_at
        assert periods[index + 1].first_seen_at == outage.ended_at
        assert periods[index - 1].state_hash == periods[index + 1].state_hash  # back to the same state
        # The synthetic GCP incident had no read impact: no GCP period is tagged.
        gcp = session.scalars(select(GrantPeriod).where(
            GrantPeriod.app == "gcp", GrantPeriod.outage_effect.is_not(None)
        )).all()
        assert gcp == []
        # Seeding again does not cut a second outage.
        PLUGIN.dev_seed(session, get_spec(), utcnow())
        assert len([p for p in timeline(session, PRIYA) if p.actual == "read failed" and p.synthetic]) == 1
    finally:
        session.close()


def test_grant_detail_labels_synthetic_history(client):
    seeded_session().close()
    detail = client.get(f"/api/v1/grants/{SAM}").json()
    assert detail["history"][-1]["synthetic"] is True  # oldest period
