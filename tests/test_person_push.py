"""A1: push failures for single people (Okta System Log)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import delete

from muster.changes import store_events
from muster.connectors.okta import _okta_event, push_signal
from muster.connectors.plugin import ChangeEvent
from muster.db import get_session_factory
from muster.evaluate import GrantResult, HopResult
from muster.models import ChangeEventRow, utcnow
from muster.pushfail import active_person_push_failures, active_push_failures, apply_push_failures

TENANT = "a1-test"


@pytest.fixture()
def session():
    s = get_session_factory()()
    s.execute(delete(ChangeEventRow).where(ChangeEventRow.tenant == TENANT))
    s.commit()
    yield s
    s.execute(delete(ChangeEventRow).where(ChangeEventRow.tenant == TENANT))
    s.commit()
    s.close()


def test_okta_person_events_are_classified():
    assert push_signal("app.user_management.grouppush.mapping.okta.users.ignored", "SUCCESS") == "push_failed_person"
    assert push_signal("application.provision.user.push", "FAILURE") == "push_failed_person"
    assert push_signal("application.provision.user.sync", "SUCCESS") == "push_succeeded_person"
    assert push_signal("application.provision.user.push_profile", None) is None
    event = _okta_event({"uuid": "e1", "published": "2026-11-16T10:00:00.000Z",
                         "eventType": "app.user_management.grouppush.mapping.okta.users.ignored",
                         "displayMessage": "Okta users ignored while pushing group",
                         "outcome": {"result": "SUCCESS"},
                         "target": [{"type": "UserGroup", "displayName": "eng-platform"},
                                    {"type": "User", "alternateId": "Ana@acme.test"},
                                    {"type": "AppInstance", "displayName": "Google Workspace"}]})
    assert event.signal == "push_failed_person" and event.people == ("Ana@acme.test",)


def _grant(email: str, group: str, app_status: str) -> GrantResult:
    hops = (HopResult("idp_group", "IdP group", "ok", "present", "read"),
            HopResult("push", "Push channel", "ok", "healthy", "mapping read"),
            HopResult("app_state", "App state", app_status, "member", "read"))
    return GrantResult(id=f"{TENANT}:{email}:{group}:{app_status}", baseline_id="b", person_id=email.split("@")[0],
                       person_name=email, person_email=email, app="workspace", group=group, chain="c",
                       result="drifted" if app_status == "drift" else "conformant", phase=None, region=None,
                       verification="verified_at_app", expected="x", actual="y", age_minutes=5, hops=hops)


def _event(now, minutes: int, action: str, outcome: str, people: tuple[str, ...], groups: tuple[str, ...] = (),
           reason: str | None = None) -> ChangeEvent:
    return ChangeEvent(external_id=f"{action}-{minutes}-{people}", occurred_at=now - timedelta(minutes=minutes),
                       actor="system", action=action, summary="Okta users ignored while pushing group"
                       if "ignored" in action else "Create user in Google Workspace",
                       groups=groups, people=people, outcome=outcome,
                       raw=json.dumps({"outcome": {"result": outcome, "reason": reason}}),
                       signal=push_signal(action, outcome))


def test_a_skipped_person_gets_the_push_as_root_cause(session):
    now = utcnow()
    store_events(session, TENANT, "okta", [
        _event(now, 20, "app.user_management.grouppush.mapping.okta.users.ignored", "SUCCESS",
               ("ana@acme.test",), ("eng-platform",)),
        _event(now, 15, "application.provision.user.push", "FAILURE", ("bo@acme.test",), (),
               reason="Email address already in use"),
    ])
    session.commit()
    people = active_person_push_failures(session, TENANT, now)
    assert set(people) == {("ana@acme.test", "eng-platform"), ("bo@acme.test", "*")}
    # The group-level map has nothing: the push of the group looks healthy.
    assert active_push_failures(session, TENANT, now) == {}

    ana_broken, ana_other_group, ana_fine, bo_any, cy = apply_push_failures([
        _grant("ana@acme.test", "eng-platform", "drift"),
        _grant("ana@acme.test", "sales-emea", "drift"),  # another group: not this event
        _grant("ana@acme.test", "eng-platform", "ok"),  # looks fine: never flagged
        _grant("bo@acme.test", "people-ops", "drift"),  # no group in the event: any failing grant
        _grant("cy@acme.test", "eng-platform", "drift"),  # nobody reported
    ], {}, people)
    push = next(h for h in ana_broken.hops if h.kind == "push")
    assert push.status == "drift" and "skipped or failed this person" in push.detail
    assert "not assigned to the app" in push.note
    assert next(h for h in ana_broken.hops if h.kind == "app_state").caused_by == "push"
    for untouched in (ana_other_group, ana_fine, cy):
        assert next(h for h in untouched.hops if h.kind == "push").status == "ok"
    assert "Email address already in use" in next(h for h in bo_any.hops if h.kind == "push").note


def test_a_later_success_clears_the_person(session):
    now = utcnow()
    store_events(session, TENANT, "okta", [
        _event(now, 30, "application.provision.user.push", "FAILURE", ("bo@acme.test",)),
        _event(now, 5, "application.provision.user.sync", "SUCCESS", ("bo@acme.test",)),
    ])
    session.commit()
    assert active_person_push_failures(session, TENANT, now) == {}


def test_a_group_failure_wins_for_the_same_grant(session):
    now = utcnow()
    group_row = ChangeEventRow(id="g1", tenant=TENANT, source="okta", external_id="g1", occurred_at=now,
                               action="application.provision.group_push.push_memberships",
                               summary="Push memberships failed", signal="push_failed",
                               groups='["eng-platform"]', people="[]", raw="{}")
    person_row = ChangeEventRow(
        id="p1", tenant=TENANT, source="okta", external_id="p1", occurred_at=now,
        action="application.provision.user.push", summary="Create user failed", signal="push_failed_person",
        groups="[]", people='["ana@acme.test"]', raw="{}")
    (result,) = apply_push_failures([_grant("ana@acme.test", "eng-platform", "drift")],
                                    {"eng-platform": group_row}, {("ana@acme.test", "*"): person_row})
    assert "Okta reported a push failure" in next(h for h in result.hops if h.kind == "push").detail
