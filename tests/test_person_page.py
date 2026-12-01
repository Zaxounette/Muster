"""M8 (P5): the person page shows expected access with its arrival, and open risks."""

from __future__ import annotations

from sqlalchemy import select

from muster.db import get_session_factory
from muster.models import Finding, Grant, Risk


def _key_for(client, person_id):
    people = client.get("/api/v1/people").json()["people"]
    return next(p["key"] for p in people if p["person_id"] == person_id)


def test_the_person_page_lists_expected_access_with_arrival(client):
    with get_session_factory()() as session:
        grant = session.scalars(select(Grant).where(Grant.lifecycle == "active").order_by(Grant.person_id)).first()
        who, count = grant.person_id, len(session.scalars(select(Grant).where(Grant.person_id == grant.person_id)).all())
    body = client.get("/api/v1/people/detail", params={"key": _key_for(client, who)}).json()
    assert len(body["access"]) == count
    for row in body["access"]:
        assert {"app", "group", "result", "arrived_at", "minutes", "took", "issue_id"} <= set(row)
        if row["result"] == "conformant":
            assert row["arrived_at"]
        if row["minutes"] is not None:
            assert row["took"].endswith(("min", "h", "days"))
    # Problems first.
    results = [r["result"] == "conformant" for r in body["access"]]
    assert results == sorted(results)
    assert "tools" in body and "risks" in body


def test_the_person_page_lists_open_risks_with_their_issue(client):
    with get_session_factory()() as session:
        row = session.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id)
                              .where(Finding.status == "open", Risk.person_id != "")).first()
        if row is None:
            return
        finding, risk = row
        who = risk.person_id
    people = client.get("/api/v1/people").json()["people"]
    match = [p for p in people if p["person_id"] == who]
    if not match:
        return
    body = client.get("/api/v1/people/detail", params={"key": match[0]["key"]}).json()
    assert any(r["finding_id"] == finding.id and r["issue_id"] == finding.group_id for r in body["risks"])


def test_a_movers_access_counts_from_the_move():
    from datetime import timedelta

    from muster.models import GrantPeriod, utcnow
    from muster.person_page import person_story

    now = utcnow()
    with get_session_factory()() as session:
        session.add(Grant(id="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:test:mover", tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", baseline_id="b", person_id="u-move",
                          person_name="Move", person_email=None, app="workspace", group_name="eng",
                          chain="c", result="conformant", phase=None, verification="config_and_logs",
                          expected="", actual="", lifecycle="mover", lifecycle_since=now - timedelta(hours=3)))
        common = dict(tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", grant_id="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:test:mover", person_id="u-move", baseline_id="b",
                      app="workspace", state_hash="x", verification="config_and_logs", expected="",
                      actual="", hops="[]", changes="[]", runs=1)
        session.add(GrantPeriod(result="drifted", first_seen_at=now - timedelta(days=5),
                                last_confirmed_at=now - timedelta(hours=2), ended_at=now - timedelta(hours=2),
                                end_reason="changed", **common))
        session.add(GrantPeriod(result="conformant", first_seen_at=now - timedelta(hours=2),
                                last_confirmed_at=now, **common))
        session.commit()
        [row] = person_story(session, "u-move")["access"]
        assert row["minutes"] == 60 and row["took"] == "1 h"
        assert row["arrived_before_history"] is False
