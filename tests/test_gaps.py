from __future__ import annotations

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors import demo_data as demo_data_module
from muster.connectors.base import Observation, Person, Stage
from muster.connectors.slack import PLAN_SCIM, PLAN_USERGROUPS, SlackCoverageGap, SlackPlugin
from muster.db import get_session_factory
from muster.models import CoverageGap, Finding
from muster.service import reconcile
from muster.spec import GrantTarget

YUI = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:contractors:slack:auto:contractors:u-seven"


def run(world=None) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), world or DemoDataWorld())
    finally:
        session.close()


def test_plan_gated_step_is_a_gap_not_a_finding(client):
    run()
    findings = client.get("/api/v1/findings", params={"status": "all", "app": "slack"}).json()
    assert all(f["grant_id"] != YUI or f["status"] == "closed" for f in findings["findings"])

    gaps = client.get("/api/v1/coverage-gaps").json()
    assert gaps["total"] == 1
    gap = gaps["gaps"][0]
    assert gap["grant_id"] == YUI and gap["hop"]["kind"] == "scim"
    assert "Business+" in gap["requirement"]
    assert gaps["groups"][0]["grants"] == 1

    # The grant stays honestly unverifiable, and the hop carries the gap.
    detail = client.get(f"/api/v1/grants/{YUI}").json()
    assert detail["result"] == "unverifiable"
    scim = next(h for h in detail["hops"] if h["kind"] == "scim")
    assert scim["gap"] and scim["status"] == "unk"


class _YuiAlsoMissing(DemoDataWorld):
    """Same plan gap, plus a real failure on another step of the same chain."""

    def observe(self, target, person_id):
        observation = super().observe(target, person_id)
        if (target.app, target.group, person_id) != ("slack", "contractors", "u-seven"):
            return observation
        stages = tuple(
            Stage(s.kind, s.name, "drift", "Slack account is deactivated", "users.list read")
            if s.kind == "app_presence" else s
            for s in observation.stages
        )
        return Observation(stages=stages, expected="active seat", actual="deactivated")


def test_real_failure_beside_a_gap_is_still_a_finding():
    try:
        run(_YuiAlsoMissing())
        session = get_session_factory()()
        try:
            finding = next(
                f for f in session.query(Finding).filter(Finding.grant_id == YUI)
                if f.status == "open"
            )
            assert finding.hop_kind == "app_presence"
            assert session.query(CoverageGap).filter(
                CoverageGap.grant_id == YUI, CoverageGap.status == "open"
            ).count() == 1
        finally:
            session.close()
    finally:
        run()


def test_gap_closes_when_the_plan_allows_the_read(monkeypatch):
    run()

    class _Upgraded(DemoDataWorld):
        def observe(self, target, person_id):
            observation = super().observe(target, person_id)
            if (target.app, target.group) != ("slack", "contractors"):
                return observation
            stages = tuple(
                Stage(s.kind, s.name, "ok", "Slack SCIM · user present", "SCIM read")
                if s.kind == "scim" else s
                for s in observation.stages
            )
            return Observation(stages=stages, expected="SCIM managed", actual="present")

    try:
        run(_Upgraded())
        session = get_session_factory()()
        try:
            gap = session.query(CoverageGap).filter(CoverageGap.grant_id == YUI).one()
            assert gap.status == "closed"
        finally:
            session.close()
    finally:
        run()


class _FakeConnector:
    def __init__(self, error: str | None = None, scim: bool = False) -> None:
        self.error = error
        self.scim = scim

    def find_user(self, email):
        return {"id": "U1", "profile": {"email": email}, "deleted": False, "is_restricted": False}

    def user_group_members(self, group):
        raise SlackCoverageGap(self.error)

    def scim_available(self):
        return self.scim


PERSON = Person("u-1", "One", "one@acme.test", "active", {})


def test_slack_marks_plan_limits_as_gaps_but_not_missing_scopes():
    plan = SlackPlugin(_FakeConnector("Slack API error on usergroups.list: paid_teams_only"))
    stage = plan._usergroup_stage("eng", PERSON)
    assert stage.gap == PLAN_USERGROUPS

    scope = SlackPlugin(_FakeConnector("Slack token is missing scope 'usergroups:read'; add it"))
    stage = scope._usergroup_stage("eng", PERSON)
    assert stage.gap is None  # an operator can fix a scope: that stays a finding

    no_scim = SlackPlugin(_FakeConnector(scim=False))
    observation = no_scim.observe(GrantTarget(app="slack", group="eng", path="group"), PERSON)
    assert next(s for s in observation.stages if s.kind == "scim").gap == PLAN_SCIM
    assert demo_data_module  # the synthetic plan gap lives in the demo data world
