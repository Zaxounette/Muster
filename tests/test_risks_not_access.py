"""M1: access only from baselines; anything a check finds is a risk (its own object)."""

from __future__ import annotations

from sqlalchemy import select

from muster.db import get_session_factory
from muster.models import ACCESS_LIFECYCLES, Finding, Grant, Risk


def test_the_grants_table_holds_access_only():
    with get_session_factory()() as session:
        lifecycles = set(session.scalars(select(Grant.lifecycle).distinct()))
        assert lifecycles <= set(ACCESS_LIFECYCLES)
        assert session.scalar(select(Grant.id).where(Grant.baseline_id == "no-baseline")) is None
        sources = set(session.scalars(select(Risk.source).distinct()))
        assert {"unexplained", "config"} <= sources
        # A finding is about an access or a risk, never both.
        for f in session.scalars(select(Finding)):
            assert bool(f.grant_id) != bool(f.risk_id)


def test_one_denominator_on_every_page(client):
    overview = client.get("/api/v1/overview").json()
    total = overview["grants"]["total"]
    assert total == client.get("/api/v1/grants", params={"limit": 1000}).json()["total"]
    assert total == sum(c["total"] for c in overview["chains"])
    coverage = client.get("/api/v1/coverage").json()
    assert total == sum(coverage["summary"]["levels"].values())
    rows = client.get("/api/v1/grants", params={"limit": 1000}).json()["grants"]
    assert all(r["baseline_id"] != "no-baseline" for r in rows)
    assert all(r["kind"] == "access" for r in rows)


def test_a_risk_has_its_own_view_and_its_issue_points_at_it(client):
    groups = client.get("/api/v1/finding-groups", params={"status": "all"}).json()["groups"]
    members = [m for g in groups for m in g["members"]]
    risky = [m for m in members if m["risk_id"]]
    assert risky and all(m["grant_id"] is None for m in risky)
    assert any(m["grant_id"] and m["risk_id"] is None for m in members)
    detail = client.get(f"/api/v1/risks/{risky[0]['risk_id']}").json()
    assert detail["kind"] == "risk" and detail["hops"] and detail["history"] == []
    assert detail["finding"] and detail["finding"]["id"] == risky[0]["finding_id"]
    # A risk is not an access, and an access is not a risk.
    assert client.get(f"/api/v1/grants/{risky[0]['risk_id']}").status_code == 404
    access = next(m["grant_id"] for m in members if m["grant_id"])
    assert client.get(f"/api/v1/risks/{access}").status_code == 404
    # Finding rows name the subject.
    finding = client.get("/api/v1/findings", params={"status": "all"}).json()
    rows = finding.get("findings", finding)
    assert any(r.get("risk_id") for r in rows) and any(r.get("grant_id") for r in rows)
