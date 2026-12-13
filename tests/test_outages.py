"""Vendor outages in grant history: impact tags a period, no impact changes nothing."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import delete, select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import Finding, GrantPeriod, VendorIncident, VendorStatus, utcnow
from muster.outages import attribute_outages, effect_of
from muster.service import reconcile
from muster.status import Incident, StatusSource, collect_status

YUI = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:contractors:slack:auto:contractors:u-seven"
PRIYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:sales-emea:slack:auto:sales-emea:u-kira"


class _SlackDown(DemoDataWorld):
    def observe(self, target, person_id):
        if target.app == "slack" and target.group == "contractors":
            raise TimeoutError("users.list did not answer")
        return super().observe(target, person_id)


def _open_period(session, grant_id) -> GrantPeriod:
    return session.scalars(
        select(GrantPeriod).where(GrantPeriod.grant_id == grant_id, GrantPeriod.ended_at.is_(None))
    ).one()


def test_effect_of_steps():
    failed = {"kind": "app_state", "status": "unk", "proof_limit": "read_failed"}
    drift = {"kind": "scim", "status": "drift"}
    gap = {"kind": "scim", "status": "unk", "gap": "Business+"}
    assert effect_of([{"kind": "rule", "status": "ok"}]) is None
    assert effect_of([failed, gap]) == "outage"  # a plan gap is not a failure
    assert effect_of([failed, drift]) == "partial"
    # Periods stored before hops carried proof_limit.
    legacy = {"kind": "app_state", "status": "unk",
              "evidence": "connector error; no statement about actual access"}
    assert effect_of([legacy]) == "outage"


def test_failed_read_during_an_incident_is_an_outage_period(client):
    session = get_session_factory()()
    # Park the demo data tenant's own Slack incidents so this test controls timing.
    saved = {
        i.id: (i.state, i.started_at, i.resolved_at)
        for i in session.scalars(select(VendorIncident).where(VendorIncident.app == "slack"))
    }
    for incident in session.scalars(select(VendorIncident).where(VendorIncident.app == "slack")):
        incident.state, incident.resolved_at = "resolved", incident.started_at
    session.commit()
    try:
        reconcile(session, get_spec(), _SlackDown())
        period = _open_period(session, YUI)
        assert period.result == "unverifiable" and period.outage_effect is None  # no incident yet

        # The vendor posts the incident later, but it began before the read failed.
        now = utcnow()
        incident = VendorIncident(
            id="test-slack-outage", app="slack", external_id="test-slack-outage",
            title="Slack Web API: timeouts", state="active", impact="major",
            started_at=now - timedelta(minutes=10), url="https://status.slack.com/", detail="",
        )
        session.add(incident)
        # A GCP incident with no failed read: no impact.
        session.add(VendorIncident(
            id="test-gcp-no-impact", app="gcp", external_id="test-gcp-no-impact",
            title="Console latency", state="active", impact="minor",
            started_at=now - timedelta(minutes=20), url="", detail="",
        ))
        session.flush()
        before_hash = period.state_hash
        assert attribute_outages(session, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", now) >= 1
        session.commit()

        period = _open_period(session, YUI)
        assert period.outage_effect == "outage"
        assert json.loads(period.outage)["title"] == "Slack Web API: timeouts"
        assert period.state_hash == before_hash  # metadata only: still change-only
        gcp = session.scalars(select(GrantPeriod).where(
            GrantPeriod.app == "gcp", GrantPeriod.outage_effect.is_not(None),
        )).all()
        assert gcp == []

        # The finding is untouched: incidents never close, mute or downgrade it.
        # The newest finding is the one the failed read opened. Order it: without
        # ORDER BY, Postgres may return an older, closed finding of the grant (#66).
        finding = session.scalars(
            select(Finding).where(Finding.grant_id == YUI).order_by(Finding.first_seen.desc())
        ).first()
        assert finding is not None and finding.status == "open"

        history = client.get(f"/api/v1/grants/{YUI}").json()["history"]
        assert history[0]["outcome"] == "outage" and history[0]["result"] == "unverifiable"
        assert history[0]["outage"]["impact"] == "major"

        # The resolution time reaches the snapshot on the next attribution.
        incident.state, incident.resolved_at = "resolved", utcnow()
        attribute_outages(session, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e")
        session.commit()
        assert json.loads(_open_period(session, YUI).outage)["resolved_at"] is not None
    finally:
        session.execute(delete(VendorIncident).where(
            VendorIncident.id.in_(["test-slack-outage", "test-gcp-no-impact"])
        ))
        for incident in session.scalars(select(VendorIncident).where(VendorIncident.id.in_(list(saved)))):
            incident.state, incident.started_at, incident.resolved_at = saved[incident.id]
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()


def test_failure_that_began_before_the_incident_is_not_blamed():
    session = get_session_factory()()
    now = utcnow()
    period = GrantPeriod(
        tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", grant_id="test:outage:early", person_id="u-x", baseline_id="b",
        app="demo-outage", state_hash="x", result="unverifiable", verification="unverifiable",
        expected="as declared", actual="read failed",
        hops=json.dumps([{"kind": "app_state", "status": "unk", "proof_limit": "read_failed"}]),
        first_seen_at=now - timedelta(hours=3), last_confirmed_at=now, runs=1,
    )
    session.add(period)
    session.commit()
    source = StatusSource(app="demo-outage", format="inline", inline=(Incident(
        external_id="demo-1", title="Demo API errors", state="active", impact="major",
        started_at=now - timedelta(minutes=15),
    ),))
    try:
        collect_status(session, [source], now=now, apps={"demo-outage"})
        assert session.get(GrantPeriod, period.id).outage_effect is None

        # Same failure, but it began during the incident: the status poll tags it.
        period.first_seen_at = now - timedelta(minutes=5)
        session.commit()
        collect_status(session, [source], now=now + timedelta(seconds=301), apps={"demo-outage"})
        assert session.get(GrantPeriod, period.id).outage_effect == "outage"
    finally:
        session.execute(delete(GrantPeriod).where(GrantPeriod.grant_id == "test:outage:early"))
        session.execute(delete(VendorIncident).where(VendorIncident.app == "demo-outage"))
        session.execute(delete(VendorStatus).where(VendorStatus.app == "demo-outage"))
        session.commit()
        session.close()
