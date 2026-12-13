from __future__ import annotations

from contextlib import contextmanager

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.service import reconcile

YUI = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:contractors:slack:auto:contractors:u-seven"
FED = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:finance:gcp:federation:fin-analysts:u-dax"


def run(world=None) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), world or DemoDataWorld())
    finally:
        session.close()


def item(report: dict, code: str) -> dict:
    return next(i for i in report["backlog"] if i["code"] == code)


@contextmanager
def incidents(*apps: str):
    """Exactly these apps have an active incident during the block; the
    incidents other tests rely on are restored afterwards."""
    from sqlalchemy import delete, select

    from muster.models import VendorIncident, utcnow

    session = get_session_factory()()
    active = [i.id for i in session.scalars(select(VendorIncident).where(VendorIncident.state == "active"))]
    try:
        for row in session.scalars(select(VendorIncident).where(VendorIncident.id.in_(active))):
            row.state = "resolved"
        for app in apps:
            session.add(VendorIncident(id=f"test-{app}", app=app, external_id=f"test-{app}",
                                       title="Slack is down", state="active", impact="major",
                                       started_at=utcnow(), url=""))
        session.commit()
        yield
    finally:
        session.execute(delete(VendorIncident).where(VendorIncident.id.like("test-%")))
        for row in session.scalars(select(VendorIncident).where(VendorIncident.id.in_(active))):
            row.state = "active"
        session.commit()
        session.close()


def test_levels_backlog_and_next_steps(client):
    with incidents():
        run()
        report = client.get("/api/v1/coverage").json()
    summary = report["summary"]
    assert sum(summary["levels"].values()) == summary["grants"] == 26
    assert 0 < summary["verified_share"] < 100

    plan = item(report, "plan_limit")
    assert plan["actor"] == "plan" and "Business+" in plan["next_step"]
    assert plan["examples"][0]["grant_id"] == YUI

    usage = item(report, "usage_not_observed")
    assert usage["actor"] == "product" and usage["grants"] == 6  # every federation grant
    assert set(usage["apps"]) == {"gcp"}

    failed = item(report, "read_failed")
    assert failed["actor"] == "connector" and failed["examples"][0]["person"] == "Kira Nerys"

    # Fixable items come before plan and product limits.
    actors = [i["actor"] for i in report["backlog"]]
    assert actors.index("connector") < actors.index("plan") < actors.index("product")


    apps = {a["app"]: a for a in report["by_app"]}
    assert set(apps) == {"workspace", "gcp", "slack"}
    # 6 federation grants, plus Leo: his binding is still propagating.
    assert apps["gcp"]["levels"]["config_and_logs"] == 7
    assert item(report, "config_only")["examples"][0]["person"] == "Montgomery Scott"
    assert report["trend"] and report["trend"][-1]["total"] == 26


def test_a_failed_read_during_a_vendor_incident_is_the_vendors(client):
    # Design critique: "A read failed: Your connector" blamed the user while
    # Slack had an active incident.
    with incidents("slack"):
        run()
        failed = item(client.get("/api/v1/coverage").json(), "read_failed")
    assert failed["actor"] == "vendor" and failed.get("incident") is True
    assert "Slack is down" in failed["next_step"]


def test_filters_and_grant_fields(client):
    run()
    only = client.get("/api/v1/coverage", params={"reason": "plan_limit"}).json()
    assert [g["id"] for g in only["grants"]] == [YUI]

    # Two resolution paths: a higher plan (coverage) or a fix in a tool (accuracy).
    full = client.get("/api/v1/coverage").json()
    assert full["summary"]["paths"]["coverage"] == {"items": 1, "grants": 1}
    assert full["summary"]["paths"]["accuracy"]["items"] == 3
    assert item(full, "plan_limit")["path"] == "coverage"
    assert {i["path"] for i in full["backlog"] if i["code"] != "plan_limit"} == {"accuracy"}
    acc = client.get("/api/v1/coverage", params={"path": "accuracy"}).json()
    assert all(i["path"] == "accuracy" for i in acc["backlog"])
    assert YUI not in [g["id"] for g in acc["grants"]]
    assert client.get("/api/v1/coverage", params={"path": "other"}).status_code == 422
    assert client.get("/api/v1/coverage", params={"app": "gcp"}).json()["summary"]["grants"] == 10

    fed = client.get(f"/api/v1/grants/{FED}").json()
    assert any(h["proof_limit"] == "usage_not_observed" for h in fed["hops"])


class _SlackDown(DemoDataWorld):
    def observe(self, target, person_id):
        if target.app == "slack" and target.group == "contractors":
            raise TimeoutError("users.list did not answer")
        return super().observe(target, person_id)


def test_failed_read_is_a_connector_item(client):
    try:
        run(_SlackDown())
        report = client.get("/api/v1/coverage", params={"reason": "read_failed"}).json()
        assert YUI in [g["id"] for g in report["grants"]]
        yui = next(g for g in report["grants"] if g["id"] == YUI)
        assert yui["verification"] == "unverifiable"
        assert "test read" in yui["reasons"][0]["next_step"]
    finally:
        run()
