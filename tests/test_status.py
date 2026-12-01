from __future__ import annotations

from datetime import datetime, timedelta

import httpx
from sqlalchemy import delete

from muster.api import get_spec
from muster.connectors import ConnectorError, DemoDataWorld
from muster.db import get_session_factory
from muster.evaluate import evaluate
from muster.models import VendorIncident, VendorStatus
from muster.status import (
    Incident,
    StatusSource,
    collect_status,
    parse_google_incidents,
    parse_rss,
    parse_statuspage,
)

NOW = datetime(2026, 11, 13, 12, 0, 0)


def test_statuspage_marks_active_and_resolved():
    payload = {
        "status": {"indicator": "major", "description": "Partial system outage"},
        "incidents": [
            {
                "id": "inc-1",
                "name": "API timeouts",
                "status": "investigating",
                "impact": "major",
                "created_at": "2026-11-13T11:00:00Z",
                "updated_at": "2026-11-13T11:30:00Z",
                "shortlink": "https://stspg.io/inc-1",
                "incident_updates": [{"body": "We are investigating."}],
            },
            {
                "id": "inc-2",
                "name": "Earlier login errors",
                "status": "resolved",
                "impact": "minor",
                "created_at": "2026-11-12T09:00:00Z",
                "resolved_at": "2026-11-12T10:00:00Z",
            },
        ],
    }
    incidents = parse_statuspage(payload)
    assert [i.state for i in incidents] == ["active", "resolved"]
    assert incidents[0].impact == "major"
    assert incidents[0].started_at == datetime(2026, 11, 13, 11, 0, 0)
    assert incidents[0].detail == "We are investigating."


def test_google_incidents_use_end_and_latest_status():
    payload = [
        {
            "id": "g1",
            "begin": "2026-11-13T10:00:00+00:00",
            "modified": "2026-11-13T11:00:00+00:00",
            "external_desc": "**Summary:**\nElevated errors on API calls",
            "most_recent_update": {"status": "SERVICE_DISRUPTION", "when": "2026-11-13T11:00:00+00:00"},
            "status_impact": "SERVICE_DISRUPTION",
            "service_name": "Google Cloud IAM",
            "uri": "incidents/g1",
        },
        {
            "id": "g2",
            "begin": "2026-11-10T10:00:00+00:00",
            "end": "2026-11-10T12:00:00+00:00",
            "external_desc": "Resolved issue",
            "most_recent_update": {"status": "AVAILABLE"},
            "status_impact": "SERVICE_INFORMATION",
            "uri": "incidents/g2",
        },
    ]
    incidents = parse_google_incidents(payload, base_url="https://status.cloud.google.com")
    assert incidents[0].state == "active"
    assert incidents[0].impact == "major"
    assert incidents[0].url == "https://status.cloud.google.com/incidents/g1"
    assert incidents[0].title.startswith("Google Cloud IAM:")
    assert incidents[1].state == "resolved"
    assert incidents[1].impact == "minor"


def _rss(items: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Slack System Status</title>{items}</channel></rss>"""


def test_rss_recent_unresolved_is_active_history_is_not():
    recent = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    old = (NOW - timedelta(days=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    payload = _rss(f"""
      <item><title>Incident: API timeouts</title>
        <description>We are investigating timeouts on users.list.</description>
        <pubDate>{recent}</pubDate><guid>https://status.example/1</guid>
        <link>https://status.example/1</link></item>
      <item><title>Incident: Older unresolved wording</title>
        <description>We are still investigating.</description>
        <pubDate>{old}</pubDate><guid>https://status.example/2</guid></item>
      <item><title>Incident: Slow responses</title>
        <description>This issue is now resolved for all users.</description>
        <pubDate>{recent}</pubDate><guid>https://status.example/3</guid></item>
    """)
    incidents = parse_rss(payload, now=NOW)
    assert [i.state for i in incidents] == ["active", "resolved", "resolved"]
    assert incidents[0].url == "https://status.example/1"
    assert incidents[0].detail.startswith("We are investigating")


def test_atom_entries_are_supported():
    published = (NOW - timedelta(minutes=30)).isoformat() + "Z"
    payload = f"""<?xml version="1.0" encoding="utf-8"?>
      <feed xmlns="http://www.w3.org/2005/Atom">
        <entry>
          <title>Degraded performance</title>
          <id>urn:atom:1</id>
          <updated>{published}</updated>
          <link href="https://status.example/atom-1"/>
          <summary>Investigating elevated error rates.</summary>
        </entry>
      </feed>"""
    [incident] = parse_rss(payload, now=NOW)
    assert incident.state == "active"
    assert incident.external_id == "urn:atom:1"
    assert incident.url == "https://status.example/atom-1"


def test_collect_status_isolates_a_failing_source(monkeypatch):
    class FailClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            raise httpx.TimeoutException("timed out")

    monkeypatch.setattr("muster.outbound.client", FailClient)
    sources = [
        StatusSource(app="demo-app", format="inline", inline=(
            Incident(external_id="a", title="Active outage", state="active", impact="major"),
        )),
        StatusSource(app="okta", format="statuspage", url="https://status.okta.com/api/v2/summary.json"),
    ]
    session = get_session_factory()()
    try:
        rows = collect_status(session, sources, apps={"demo-app", "okta"})
        by_app = {row.app: row for row in rows}
        assert by_app["demo-app"].state == "outage"
        assert by_app["okta"].state == "unknown"
        assert "timed out" in (by_app["okta"].error or "")
        assert session.get(VendorStatus, "demo-app").summary.startswith("1 active")
    finally:
        session.execute(delete(VendorIncident).where(VendorIncident.app.in_(["demo-app", "okta"])))
        session.execute(delete(VendorStatus).where(VendorStatus.app.in_(["demo-app", "okta"])))
        session.commit()
        session.close()


def test_observe_failure_is_unverifiable_and_never_fatal():
    class FlakyWorld(DemoDataWorld):
        def observe(self, target, person_id):
            if target.app == "slack":
                raise ConnectorError("users.list timed out after 10s")
            return super().observe(target, person_id)

    results = evaluate(get_spec(), FlakyWorld(), apps={"slack"})
    assert len(results) == 2  # the whole app is read, nothing aborts the pass
    assert {r.result for r in results} == {"unverifiable"}
    failed_hops = [h for r in results for h in r.hops if h.status == "unk"]
    assert any("did not respond" in h.detail for h in failed_hops)
    assert any("never right, never not right" in (h.note or "") for h in failed_hops)


def test_overview_exposes_vendor_status_and_active_incidents(client):
    body = client.get("/api/v1/overview").json()
    status = {row["app"]: row for row in body["vendor_status"]}
    assert status["slack"]["state"] == "outage"
    assert status["workspace"]["state"] == "operational"
    assert status["gcp"]["state"] == "operational"
    assert len(body["active_incidents"]) == 1
    assert body["active_incidents"][0]["app"] == "slack"


def test_findings_carry_incident_context_only_for_that_app(client):
    slack = client.get("/api/v1/findings", params={"app": "slack"}).json()
    assert slack["total"] == 1  # Yui's plan gap is not a finding
    for finding in slack["findings"]:
        assert finding["vendor_incident"]["app"] == "slack"
        assert "Slack Web API" in finding["vendor_incident"]["title"]

    workspace = client.get("/api/v1/findings", params={"app": "workspace"}).json()
    assert workspace["total"] > 0
    assert all(f["vendor_incident"] is None for f in workspace["findings"])


def test_incidents_endpoint_filters_by_state_and_app(client):
    active = client.get("/api/v1/incidents", params={"state": "active"}).json()
    assert active["total"] == 1
    assert active["incidents"][0]["state"] == "active"

    resolved = client.get("/api/v1/incidents", params={"state": "resolved"}).json()
    assert resolved["total"] == 1
    assert resolved["incidents"][0]["state"] == "resolved"

    slack = client.get("/api/v1/incidents", params={"app": "slack"}).json()
    assert slack["total"] == 2
    assert client.get("/api/v1/incidents", params={"app": "workspace"}).json()["total"] == 0


def test_outage_does_not_change_real_drift_verdicts(client):
    # Priya's SCIM drift survives the outage: context is not exoneration.
    slack = client.get("/api/v1/findings", params={"app": "slack"}).json()
    by_person = {f["grant"]["person"]["name"]: f for f in slack["findings"]}
    assert by_person["Priya Nair"]["severity"] == "high"
    assert by_person["Priya Nair"]["status"] == "open"


def test_seat_check_failure_is_visible_on_the_grant(client):
    listing = client.get("/api/v1/grants", params={"app": "slack"}).json()
    priya = next(g for g in listing["grants"] if g["person"]["name"] == "Priya Nair")
    detail = client.get(f"/api/v1/grants/{priya['id']}").json()
    seat = next(h for h in detail["hops"] if h["kind"] == "app_presence")
    assert seat["status"] == "unk"
    assert "timed out" in seat["detail"]


def _cleanup(session, *apps: str) -> None:
    session.execute(delete(VendorIncident).where(VendorIncident.app.in_(apps)))
    session.execute(delete(VendorStatus).where(VendorStatus.app.in_(apps)))
    session.commit()


def test_healthy_chains_are_never_polled(monkeypatch):
    calls = []

    class FailClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *args, **_kwargs):
            calls.append(args)
            raise AssertionError("a healthy chain must not trigger an HTTP call")

    monkeypatch.setattr("muster.outbound.client", FailClient)
    session = get_session_factory()()
    try:
        rows = collect_status(
            session,
            [StatusSource(app="quiet-app", format="statuspage", url="https://example.test/summary.json")],
            apps=set(),  # nothing is failing anywhere
        )
        assert rows[0].state == "idle"
        assert "skipped" in rows[0].summary
        assert calls == []
    finally:
        _cleanup(session, "quiet-app")
        session.close()


def test_at_most_one_fetch_per_app_per_interval(monkeypatch):
    calls = []

    class Response:
        text = '{"status": {"indicator": "none"}, "incidents": []}'

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url, **_kwargs):
            calls.append(url)
            return Response()

    monkeypatch.setattr("muster.outbound.client", FakeClient)
    sources = [StatusSource(app="rate-app", format="statuspage", url="https://example.test/summary.json")]
    session = get_session_factory()()
    try:
        collect_status(session, sources, now=NOW, apps={"rate-app"})
        collect_status(session, sources, now=NOW + timedelta(seconds=30), apps={"rate-app"})
        assert len(calls) == 1  # second pass is rate limited, not a new call

        collect_status(session, sources, now=NOW + timedelta(seconds=301), apps={"rate-app"})
        assert len(calls) == 2  # interval elapsed, polling resumes
    finally:
        _cleanup(session, "rate-app")
        session.close()


def test_rate_limit_keeps_the_last_real_result(monkeypatch):
    class Response:
        text = '{"status": {"indicator": "none"}, "incidents": []}'

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("muster.outbound.client", FakeClient)
    sources = [StatusSource(app="cache-app", format="statuspage", url="https://example.test/summary.json")]
    session = get_session_factory()()
    try:
        collect_status(session, sources, now=NOW, apps={"cache-app"})
        later = collect_status(session, sources, now=NOW + timedelta(seconds=60), apps={"cache-app"})
        assert later[0].checked_at == NOW  # untouched, not re-dated by a skip
        assert later[0].state == "operational"
    finally:
        _cleanup(session, "cache-app")
        session.close()

