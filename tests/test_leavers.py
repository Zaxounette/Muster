"""Leavers: the exit is checked app by app, and access that remains is critical."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from muster.api import get_spec
from muster.config import settings
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import Finding, Grant, GrantPeriod, Leaver, utcnow
from muster.service import reconcile

MARCO_SLACK = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:sales-emea:slack:auto:sales-emea:u-marco"
MARCO_ONCALL = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:emea-oncall:workspace:auto:emea-oncall:u-marco"
ELIF_GCP = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:group:eng-platform:u-elif"
ELIF_FED = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:federation:eng-platform:u-elif"
GUS_FED = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:finance:gcp:federation:fin-analysts:u-gus"
DAN_WS = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:workspace:auto:eng-platform:u-dan"


def run(world) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), world)
    finally:
        session.close()


@pytest.fixture()
def clean():
    yield
    session = get_session_factory()()
    try:
        session.execute(delete(Leaver))
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld())  # leaver grants are withdrawn
    finally:
        session.close()


def grant(session, gid) -> Grant:
    return session.get(Grant, gid)


def test_exit_checks_and_retained_access(client, clean):
    run(DemoDataWorld(leavers=True))
    session = get_session_factory()()
    try:
        slack = grant(session, MARCO_SLACK)
        assert slack.lifecycle == "leaver" and slack.expected == "removed"
        assert slack.result == "drifted" and slack.phase == "stuck"  # left 3 h ago, SLA 60 min
        finding = session.scalars(select(Finding).where(Finding.grant_id == MARCO_SLACK)).one()
        assert finding.kind == "retained_access" and finding.severity == "critical"
        # Okta still lists Marco in the group: noted, not a verdict.
        idp = next(h for h in slack.hops if h.kind == "idp_group")
        assert idp.status == "ok" and "Reactivation" in (idp.note or "")

        oncall = grant(session, MARCO_ONCALL)
        assert oncall.result == "conformant" and oncall.actual == "removed"
        assert any(h.kind == "residual" for h in oncall.hops)  # residual, shown

        elif_gcp = grant(session, ELIF_GCP)
        assert elif_gcp.result == "drifted" and elif_gcp.phase == "transient"  # left 20 min ago
        f = session.scalars(select(Finding).where(Finding.grant_id == ELIF_GCP)).one()
        assert f.kind == "retained_access" and f.severity == "high"
        assert grant(session, ELIF_FED).result == "conformant"
        assert grant(session, GUS_FED).result == "conformant"
    finally:
        session.close()

    # Baseline Watch never counts leaver grants; Leavers Watch shows only them.
    baseline = client.get("/api/v1/grants", params={"limit": 1000}).json()["grants"]
    # S4: a configuration row may name a leaver (an exit that was late); it is not access.
    assert all(not g["id"].endswith(("u-marco", "u-elif", "u-gus")) for g in baseline if g["lifecycle"] != "config")
    leaver_findings = client.get("/api/v1/findings", params={"product": "leavers"}).json()["findings"]
    assert {f["kind"] for f in leaver_findings} == {"retained_access"}
    overview = client.get("/api/v1/overview", params={"product": "leavers"}).json()
    # 6 baseline exits, plus 3 account exits from the directory (Elif's and
    # Gustavo's app accounts that no baseline covers).
    assert overview["grants"]["total"] == 9 and overview["findings"]["by_severity"]["critical"] == 1
    # Access only (M1): 26 joiner grants, plus Nora (a scripted mover) as a
    # Finance joiner. The 20 other rows of earlier versions (accounts outside
    # Okta, S1 to S10, D2 and A2 checks) are risks, not access.
    assert client.get("/api/v1/overview").json()["grants"]["total"] == 27

    body = client.get("/api/v1/leavers").json()
    states = {item["person"]["id"]: item["state"] for item in body["leavers"]}
    assert states == {"u-marco": "access_remains", "u-elif": "access_remains", "u-gus": "exit_verified"}
    assert body["counts"] == {"access_remains": 2, "exit_verified": 1}
    marco = next(i for i in body["leavers"] if i["person"]["id"] == "u-marco")
    assert marco["left_at_source"] == "directory" and marco["minutes_since_left"] >= 179


class _DanLeaves(DemoDataWorld):
    """Dan was a joiner; now the directory reports him deprovisioned."""

    def __init__(self) -> None:
        super().__init__(leavers=False)
        dan = self._people["u-dan"]
        self._people["u-dan"] = replace(dan, status="deprovisioned",
                                        status_changed=utcnow() - timedelta(minutes=10))


def test_a_joiner_who_leaves_keeps_the_grant_id_and_history_shows_the_exit(clean):
    run(DemoDataWorld())
    session = get_session_factory()()
    try:
        assert grant(session, DAN_WS).lifecycle == "active"
    finally:
        session.close()
    run(_DanLeaves())
    session = get_session_factory()()
    try:
        dan = grant(session, DAN_WS)
        assert dan.lifecycle == "leaver" and dan.result == "conformant"
        periods = list(session.scalars(
            select(GrantPeriod).where(GrantPeriod.grant_id == DAN_WS).order_by(GrantPeriod.first_seen_at)
        ))
        changes = json.loads(periods[-1].changes)
        assert {"field": "expected", "from": "as declared", "to": "removed"} in changes
        # Dan's on-call drift is a joiner finding; as a leaver it closes.
        oncall = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:emea-oncall:workspace:auto:emea-oncall:u-dan"
        assert session.scalars(select(Finding).where(
            Finding.grant_id == oncall, Finding.status != "closed")).first() is None
    finally:
        session.close()


def test_a_withdrawn_grant_that_comes_back_reuses_its_finding(clean):
    run(DemoDataWorld(leavers=True))
    run(DemoDataWorld())  # leavers gone: grants withdrawn, findings closed
    run(DemoDataWorld(leavers=True))  # back: no duplicate finding insert
    session = get_session_factory()()
    try:
        rows = session.scalars(select(Finding).where(Finding.grant_id == MARCO_SLACK)).all()
        assert len(rows) == 1 and rows[0].status == "open"
    finally:
        session.close()


class _NoRemovalRead(DemoDataWorld):
    observe_exit = None  # a plugin without RemovalProbe


def test_an_app_without_a_removal_read_is_not_proven(client, clean):
    run(_NoRemovalRead(leavers=True))
    session = get_session_factory()()
    try:
        gus = grant(session, GUS_FED)
        assert gus.result == "unverifiable"
        assert any(h.proof_limit == "removal_not_read" for h in gus.hops)
    finally:
        session.close()
    report = client.get("/api/v1/coverage", params={"reason": "removal_not_read", "product": "leavers"}).json()
    assert GUS_FED in [g["id"] for g in report["grants"]]


def test_leavers_outside_the_watch_window_are_not_checked(monkeypatch, clean):
    monkeypatch.setattr(settings, "leaver_watch_days", 1)
    run(DemoDataWorld(leavers=True))
    session = get_session_factory()()
    try:
        assert grant(session, GUS_FED) is None  # left 2 days ago
        assert grant(session, MARCO_SLACK) is not None
    finally:
        session.close()
